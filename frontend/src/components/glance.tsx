import { Card, cx } from "@/components/ui";
import type { AssetDetail } from "@/lib/types";

const DOT = { good: "bg-gain", mid: "bg-warn", bad: "bg-loss" };
const WORD = { good: "Θετικό", mid: "Ουδέτερο", bad: "Αρνητικό" };

/** What the numbers below say, in everyday words. */
export function Glance({ lines }: { lines: AssetDetail["glance"] }) {
  if (lines.length === 0) return null;
  return (
    <Card className="mt-6" title="Με μια ματιά" subtitle="Τι λένε οι αριθμοί της έρευνας, με απλά λόγια. Δεν προβλέπουν τι θα γίνει.">
      <ul className="space-y-2 text-sm text-ink-200">
        {lines.map((l) => (
          <li key={l.text} className="flex gap-3">
            <span className={cx("mt-1.5 h-2 w-2 shrink-0 rounded-full", DOT[l.tone])} role="img" aria-label={WORD[l.tone]} />
            <span>{l.text}</span>
          </li>
        ))}
      </ul>
    </Card>
  );
}
