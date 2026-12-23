import { Badge, Card } from "./ui";
import { athens, compactDollars, number } from "@/lib/format";
import type { Futures } from "@/lib/types";

const CROWD = {
  buyers: { tone: "warn", label: "Πολλοί ποντάρουν στην άνοδο", text: "Όσοι περιμένουν άνοδο πληρώνουν ακριβά για να κρατήσουν τη θέση τους. Αν η τιμή πέσει απότομα, πολλοί κλείνουν μαζί και η πτώση μεγαλώνει." },
  sellers: { tone: "warn", label: "Πολλοί ποντάρουν στην πτώση", text: "Όσοι περιμένουν πτώση πληρώνουν τους άλλους. Αν η τιμή ανέβει απότομα, κλείνουν μαζί και η άνοδος μεγαλώνει." },
  even: { tone: "default", label: "Ισορροπία", text: "Καμία πλευρά δεν πληρώνει ασυνήθιστα πολύ για τη θέση της." },
} as const;

/** What the traders of futures pay and how much they hold. It describes; the app itself never trades futures. */
export function FuturesCard({ f, className }: { f: Futures | null; className?: string }) {
  if (!f) return null;
  const c = CROWD[f.crowded];
  return (
    <Card className={className} title="Συμβόλαια (futures)" subtitle={`Τι κάνουν όσοι ποντάρουν με δανεικά. Ενημέρωση ${athens(f.retrieved_at)}`} actions={<Badge tone={c.tone}>{c.label}</Badge>}>
      <dl className="grid gap-4 text-sm sm:grid-cols-2">
        {f.exchanges.map((e) => (
          <div key={e.name}>
            <dt className="mb-1 font-medium text-ink-100">{e.name}</dt>
            <dd className="text-ink-300">
              Funding ανά 8 ώρες: <b className="tabular-nums text-ink-100">{e.funding_8h_pct == null ? "άγνωστο" : `${e.funding_8h_pct > 0 ? "+" : ""}${number(e.funding_8h_pct, 4)}%`}</b>
            </dd>
            {e.open_usd != null && <dd className="text-ink-300">Ανοιχτές θέσεις: <b className="tabular-nums text-ink-100">{compactDollars(e.open_usd)}</b></dd>}
          </div>
        ))}
      </dl>
      <p className="mt-3 text-sm text-ink-300">{c.text}</p>
      <p className="mt-2 text-xs text-ink-400">Περιγραφή μόνο: δεν μπαίνει σε σκορ, σήμα ή όριο, και το GoldSeeker δεν κάνει συναλλαγές με μόχλευση.</p>
    </Card>
  );
}
