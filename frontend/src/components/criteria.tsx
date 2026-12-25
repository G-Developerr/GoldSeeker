import type { DigestEntry } from "@/lib/types";
import { cx } from "./ui";

/** Our criteria one by one, each with its answer. A dash: not known, and what is not known does not pass. */
export function Criteria({ checks }: { checks: DigestEntry["coins"][number]["checks"] }) {
  return (
    <ul className="mt-2.5 space-y-1 border-t border-ink-800 pt-2.5 text-xs">
      {checks.map((c) => (
        <li key={c.key} className="flex items-baseline gap-2">
          <span aria-hidden className={cx("w-3 shrink-0 text-center", c.ok ? "text-gain" : c.ok === false ? "text-loss" : "text-ink-400")}>{c.ok ? "✓" : c.ok === false ? "✗" : "–"}</span>
          <span className="min-w-0 flex-1 text-ink-300">{c.label}<span className="sr-only">{c.ok ? ": περνά" : c.ok === false ? ": δεν περνά" : ": άγνωστο"}</span></span>
          <span className="max-w-[60%] text-right tabular-nums text-ink-400">{c.value}</span>
        </li>
      ))}
    </ul>
  );
}
