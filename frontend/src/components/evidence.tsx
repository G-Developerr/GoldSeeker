import type { Evidence } from "@/lib/types";
import { count, number } from "@/lib/format";
import { Card } from "./ui";

const whole = (v: number) => number(Math.round(v));
const signed = (v: number) => `${v > 0 ? "+" : ""}${number(v, 1)}%`;

/** How often the target came before the stop in similar cases of the past, always with how many they were. */
export function EvidenceCard({ e, className }: { e: Evidence | null; className?: string }) {
  if (!e) return null;
  const known = e.enough && e.target_pct != null && e.stop_pct != null;
  return (
    <Card className={className} title="Τι έγινε σε παρόμοιες περιπτώσεις" subtitle={`Ίδιο είδος σήματος: ${e.like}. ${e.coins} νομίσματα, ${e.period}.`}>
      {known ? (
        <>
          <p className="text-sm text-ink-200">
            Σε {count(e.cases, "περίπτωση", "περιπτώσεις")}, ο στόχος ήρθε <b className="text-ink-100">πριν</b> από το stop στο{" "}
            <b className="text-gain tabular-nums">{whole(e.target_pct!)}%</b> και το stop πρώτο στο <b className="text-loss tabular-nums">{whole(e.stop_pct!)}%</b>, μέσα σε {e.days} ημέρες.
          </p>
          <div className="mt-3 flex h-2.5 overflow-hidden rounded-full bg-ink-700" role="img" aria-label={`Στόχος πρώτος ${whole(e.target_pct!)}%, stop πρώτο ${whole(e.stop_pct!)}%, κανένα από τα δύο ή άγνωστη σειρά τα υπόλοιπα`}>
            <div className="h-full origin-left animate-grow bg-gain" style={{ width: `${e.target_pct}%` }} />
            <div className="h-full bg-loss" style={{ width: `${e.stop_pct}%` }} />
          </div>
          <dl className="mt-4 grid gap-3 text-sm sm:grid-cols-2">
            <div>
              <dt className="text-xs text-ink-400">Πιθανό εύρος για τον στόχο</dt>
              <dd className="tabular-nums">{whole(e.low_pct!)}% έως {whole(e.high_pct!)}%</dd>
            </div>
            <div>
              <dt className="text-xs text-ink-400">Μέσο αποτέλεσμα μετά τα κόστη</dt>
              <dd className="tabular-nums">{signed(e.avg_pct!)} (εύρος {signed(e.avg_low!)} έως {signed(e.avg_high!)})</dd>
            </div>
          </dl>
          <p className="mt-3 text-xs text-ink-400">
            Συχνά ο στόχος πιάνεται επειδή είναι κοντά, ενώ το stop κοστίζει περισσότερο: γι᾽ αυτό κοίτα και το μέσο αποτέλεσμα. Είναι τι έγινε στο παρελθόν, όχι πρόβλεψη, και δεν αλλάζει κανένα σκορ ή όριο.
          </p>
        </>
      ) : (
        <p className="text-sm text-ink-300">
          Δεν φτάνουν τα στοιχεία: βρέθηκαν μόνο {count(e.cases, "περίπτωση", "περιπτώσεις")} και χρειάζονται τουλάχιστον {e.min_cases} για να ειπωθεί ποσοστό.
        </p>
      )}
    </Card>
  );
}
