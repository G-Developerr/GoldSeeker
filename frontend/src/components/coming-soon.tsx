import Link from "next/link";
import { PLANNED } from "@/lib/planned";
import { Alert, Badge, Card, PageHeader } from "./ui";

export function ComingSoon({ feature }: { feature: keyof typeof PLANNED }) {
  const f = PLANNED[feature];
  return (
    <>
      <PageHeader
        title={f.title}
        subtitle={f.summary}
        actions={<Badge tone="gold">Έρχεται στη Φάση {f.phase}</Badge>}
      />
      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2" title="Τι θα κάνει">
          <ul className="space-y-2 text-sm text-ink-200">
            {f.will.map((w) => (
              <li key={w} className="flex gap-2.5">
                <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-gold-400" />
                <span>{w}</span>
              </li>
            ))}
          </ul>
          {f.needs && (
            <div className="mt-4">
              <Alert tone="info">{f.needs}</Alert>
            </div>
          )}
        </Card>
        <Card title="Τι μπορείς να δεις ήδη">
          <ul className="space-y-2 text-sm">
            {f.today.map((t) => (
              <li key={t.href}>
                <Link href={t.href} className="text-gold-300 hover:text-gold-400 hover:underline">
                  {t.label} →
                </Link>
              </li>
            ))}
            <li>
              <Link href={`/roadmap#phase-${f.phase}`} className="text-ink-300 hover:text-ink-100 hover:underline">
                Οδικός Χάρτης, Φάση {f.phase} →
              </Link>
            </li>
          </ul>
        </Card>
      </div>
      <p className="mt-6 text-xs text-ink-400">
        Η οθόνη αυτή δεν είναι γκρι επειδή λείπουν δεδομένα: η λειτουργία δεν έχει φτιαχτεί ακόμα. Δεν δείχνουμε ποτέ ψεύτικα νούμερα.
      </p>
    </>
  );
}
