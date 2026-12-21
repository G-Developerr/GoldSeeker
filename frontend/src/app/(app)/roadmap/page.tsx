import { Badge, Card, PageHeader } from "@/components/ui";

const PHASES: { n: number; title: string; status: "done" | "next" | "planned"; items: string[] }[] = [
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
      "Υγεία πηγών δεδομένων",
    ],
  },
  { n: 3, title: "Smart Money & θεμελιώδη", status: "next", items: ["Θεμελιώδη: DeFiLlama (TVL, έσοδα), δραστηριότητα GitHub", "Tokenomics: ξεκλειδώματα, πληθωρισμός", "Ειδήσεις από επίσημα RSS", "Δημόσια blockchain δεδομένα", "Κινήσεις μεγάλων πορτοφολιών", "Ροές από και προς ανταλλακτήρια"] },
  { n: 4, title: "Επενδυτική ευφυΐα", status: "planned", items: ["Σκορ πολλών παραγόντων και veto ρίσκου", "Λίστα παρακολούθησης", "Μέγεθος θέσης και stop-loss με τα όριά σου", "Σενάρια κέρδους/ζημιάς με χρεώσεις", "Χαρτοφυλάκιο και Ταμείο Ευκαιριών"] },
  { n: 5, title: "Αυτοματοποίηση", status: "planned", items: ["Ημερήσια σύνοψη", "Ειδοποιήσεις Telegram και email"] },
  { n: 6, title: "Μάθηση", status: "planned", items: ["Μέτρηση αποτελεσμάτων των σημάτων", "Ιστορικά δεδομένα για backtesting", "Backtesting Lab", "Paper trading", "Βαθμονόμηση πιθανοτήτων (Brier score)"] },
  { n: 7, title: "Ολοκλήρωση ERP", status: "planned", items: ["Ιστορικές αναφορές", "Υγεία συστήματος", "Κρυπτογραφημένα backups και επαναφορά"] },
  { n: 8, title: "Διανομή", status: "planned", items: ["Εκδόσεις για Windows, macOS, Linux", "Εφαρμογή υπολογιστή", "GitHub releases"] },
];

export default function RoadmapPage() {
  return (
    <>
      <PageHeader title="Οδικός Χάρτης" subtitle="Τι λειτουργεί σήμερα και τι έρχεται. Καμία οθόνη δεν δείχνει ψεύτικα δεδομένα." />
      <div className="space-y-4">
        {PHASES.map((p) => (
          <Card
            key={p.n}
            className={p.status === "done" ? "border-gain/40" : p.status === "next" ? "border-gold-600/60" : ""}
            title={
              <span id={`phase-${p.n}`} className="scroll-mt-20">
                Φάση {p.n} · {p.title}
              </span>
            }
            actions={
              p.status === "done" ? <Badge tone="gain">Έτοιμη</Badge> : p.status === "next" ? <Badge tone="gold">Επόμενη</Badge> : <Badge>Σχεδιασμένη</Badge>
            }
          >
            <ul className="grid gap-1.5 text-sm text-ink-300 sm:grid-cols-2">
              {p.items.map((i) => (
                <li key={i} className="flex gap-2">
                  <span className={p.status === "done" ? "text-gain" : "text-ink-600"}>{p.status === "done" ? "✓" : "○"}</span>
                  {i}
                </li>
              ))}
            </ul>
          </Card>
        ))}
      </div>
    </>
  );
}
