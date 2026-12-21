import { Badge, Card, PageHeader } from "@/components/ui";

const PHASES: { n: number; title: string; status: "done" | "partial" | "next" | "planned"; items: string[]; later?: string[] }[] = [
  {
    n: 1,
    title: "Θεμέλια",
    status: "done",
    items: [
      "Αρχιτεκτονική, βάση δεδομένων, migrations",
      "Σύνδεση με κωδικό, 2FA, συνεδρίες, ιστορικό ενεργειών",
      "Κρυπτογραφημένο Οικονομικό Προφίλ με έγκριση αλλαγών",
      "Προφίλ προστασίας κεφαλαίου και αποθεματικό",
      "Πλατφόρμες Αγοράς και σύγκριση χρεώσεων",
      "Κανόνας #1: καμία πληρωμή χωρίς έγκριση",
    ],
  },
  {
    n: 2,
    title: "Πληροφόρηση αγοράς",
    status: "done",
    items: [
      "Δωρεάν πηγές: CoinGecko, Binance, Kraken, Crypto.com",
      "Σάρωση των κορυφαίων 250 νομισμάτων σε στάδια (χωνί)",
      "Φίλτρα: stablecoins, wrapped, ρευστότητα, ύποπτος όγκος, παλιές τιμές",
      "Μόνο νομίσματα που διατίθενται στην πλατφόρμα σου",
      "Τεχνική ανάλυση σε κώδικα: EMA, RSI, MACD, Bollinger, ATR, στηρίξεις",
      "Έλεγχος spread στο βιβλίο εντολών",
      "Κύκλος έρευνας κάθε 3 ώρες, χωρίς επικαλύψεις",
      "Αμετάβλητο ιστορικό σημάτων από την πρώτη μέρα",
      "Σύνοψη στα ελληνικά, προαιρετικά με τοπικό AI (δωρεάν)",
      "Βοηθός με όνομα («Άργος») για ερωτήσεις: δωρεάν απαντήσεις, Claude μόνο με το δικό σου όριο",
      "Υγεία πηγών δεδομένων",
    ],
  },
  {
    n: 3,
    title: "Θεμελιώδη, ειδήσεις & γραφήματα",
    status: "partial",
    items: [
      "Σελίδα νομίσματος με γράφημα κεριών, EMA 20/50/200, όγκο και επίπεδα",
      "Θεμελιώδη: DeFiLlama (TVL, χρεώσεις, έσοδα), δραστηριότητα GitHub",
      "Tokenomics: κυκλοφορία, FDV, αραίωση, δικό μας ιστορικό προσφοράς",
      "Ειδήσεις από επίσημα RSS με σημαίες κινδύνου",
      "Κόκκινες σημαίες ανά νόμισμα",
      "Μικρά γραφήματα 7 ημερών στην Αγορά",
    ],
    later: ["Κινήσεις μεγάλων πορτοφολιών", "Ροές από και προς ανταλλακτήρια", "Ξεκλειδώματα (unlocks) από αξιόπιστη πηγή"],
  },
  {
    n: 4,
    title: "Επενδυτική ευφυΐα",
    status: "done",
    items: [
      "Σκορ πολλών παραγόντων (τεχνικά, ρευστότητα, θεμελιώδη, ειδήσεις, κλίμα) με ρυθμιζόμενα βάρη",
      "Veto ρίσκου που ακυρώνει κάθε σκορ (κρίσιμες ειδήσεις, κατάρρευση TVL, υψηλό ρίσκο)",
      "Πιθανή ευκαιρία / Ισχυρός υποψήφιος μόνο με στοιχεία από πολλούς παράγοντες",
      "Πράκτορας G: μέγεθος θέσης από τα όριά σου, το stop και τις χρεώσεις της πλατφόρμας",
      "Πράκτορας H: ελεγκτής με veto (παλιά τιμή, κακή σχέση κέρδους/ρίσκου, όρια)",
      "Σενάρια κέρδους/ζημιάς €50 – €1.000 και δικό σου ποσό, μετά τις χρεώσεις",
      "Λίστα παρακολούθησης με σημειώσεις και ειδοποιήσεις τιμής",
      "Χαρτοφυλάκιο, Κέρδη/Ζημιές και εξαγωγή CSV (κρυπτογραφημένα)",
      "Ταμείο Ευκαιριών με σταθερά όρια και έγκριση ανά χρήση",
      "Όρια συσχέτισης, συγκέντρωσης, drawdown και μηνιαίας ζημιάς",
    ],
  },
  { n: 5, title: "Αυτοματοποίηση", status: "next", items: ["Ημερήσια σύνοψη", "Ειδοποιήσεις Telegram και email"] },
  { n: 6, title: "Μάθηση", status: "planned", items: ["Μέτρηση αποτελεσμάτων των σημάτων", "Ιστορικά δεδομένα για backtesting", "Backtesting Lab", "Paper trading", "Βαθμονόμηση πιθανοτήτων (Brier score)"] },
  { n: 7, title: "Ολοκλήρωση ERP", status: "planned", items: ["Ιστορικές αναφορές", "Υγεία συστήματος", "Κρυπτογραφημένα backups και επαναφορά"] },
  { n: 8, title: "Διανομή", status: "partial", items: ["Εφαρμογή υπολογιστή με δικό της παράθυρο", "Πρόγραμμα εγκατάστασης για Windows", "Εκδόσεις για macOS και Linux", "GitHub releases"] },
];

export default function RoadmapPage() {
  return (
    <>
      <PageHeader title="Οδικός Χάρτης" subtitle="Τι λειτουργεί σήμερα και τι έρχεται. Καμία οθόνη δεν δείχνει ψεύτικα δεδομένα." />
      <div className="space-y-4">
        {PHASES.map((p) => (
          <Card
            key={p.n}
            className={p.status === "done" ? "border-gain/40" : p.status === "next" || p.status === "partial" ? "border-gold-600/60" : ""}
            title={
              <span id={`phase-${p.n}`} className="scroll-mt-20">
                Φάση {p.n} · {p.title}
              </span>
            }
            actions={
              p.status === "done" ? (
                <Badge tone="gain">Έτοιμη</Badge>
              ) : p.status === "partial" ? (
                <Badge tone="gold">Σε εξέλιξη</Badge>
              ) : p.status === "next" ? (
                <Badge tone="gold">Επόμενη</Badge>
              ) : (
                <Badge>Σχεδιασμένη</Badge>
              )
            }
          >
            <ul className="grid gap-1.5 text-sm text-ink-300 sm:grid-cols-2">
              {p.items.map((i) => (
                <li key={i} className="flex gap-2">
                  <span className={p.status === "done" || p.status === "partial" ? "text-gain" : "text-ink-600"}>
                    {p.status === "done" || p.status === "partial" ? "✓" : "○"}
                  </span>
                  {i}
                </li>
              ))}
            </ul>
            {p.later && (
              <>
                <div className="mt-3 text-[11px] uppercase tracking-wider text-ink-400">Αργότερα</div>
                <ul className="mt-1.5 grid gap-1.5 text-sm text-ink-400 sm:grid-cols-2">
                  {p.later.map((i) => (
                    <li key={i} className="flex gap-2">
                      <span className="text-ink-600">○</span>
                      {i}
                    </li>
                  ))}
                </ul>
              </>
            )}
          </Card>
        ))}
      </div>
    </>
  );
}
