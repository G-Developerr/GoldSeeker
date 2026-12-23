import { cx } from "@/components/ui";
import { count, percent, shortDay } from "@/lib/format";
import type { Flow } from "@/lib/types";

/** Buyers from the left, sellers from the right, and a mark where half is. */
export function SplitBar({ buyers }: { buyers: number }) {
  return (
    <div className="relative" role="img" aria-label={`Βιαστικές αγορές ${percent(buyers)}, βιαστικές πωλήσεις ${percent(100 - buyers)}`}>
      <div className="flex h-3 gap-0.5 overflow-hidden rounded-full">
        <span className="origin-left animate-grow bg-gain" style={{ width: `${buyers}%` }} />
        <span className="flex-1 origin-right animate-grow bg-loss" />
      </div>
      <span className="absolute -inset-y-1 left-1/2 w-px bg-ink-100" aria-hidden />
    </div>
  );
}

/** How far from its own usual: the middle is the usual week, the edges the most unusual ones of the half year. */
export function Leaning({ rank }: { rank: number }) {
  const side = rank >= 50 ? "bg-gain" : "bg-loss";
  const width = Math.abs(rank - 50);
  return (
    <span className="relative inline-block h-2 w-24 rounded-full bg-ink-700 align-middle" role="img" aria-label={`Πιο δυνατή αγορά από ${rank}% των εβδομάδων του`}>
      <span className={cx("absolute inset-y-0 rounded-full", side, (rank >= 90 || rank <= 10) ? "" : "opacity-50")} style={rank >= 50 ? { left: "50%", width: `${width}%` } : { right: "50%", width: `${width}%` }} />
      <span className="absolute -inset-y-0.5 left-1/2 w-px bg-ink-300" aria-hidden />
    </span>
  );
}

/** Each day above or below half. Drawn around the middle, because the share only ever moves a little. */
export function FlowDays({ days, until }: { days: (number | null)[]; until: string }) {
  const far = Math.max(3, ...days.map((d) => Math.abs((d ?? 50) - 50)));
  const step = 300 / days.length;
  const more = days.filter((d) => d != null && d > 50).length;
  const first = new Date(`${until}T12:00:00Z`);
  first.setUTCDate(first.getUTCDate() - days.length + 1);
  return (
    <div>
      <svg viewBox="0 0 300 80" preserveAspectRatio="none" className="animate-reveal block h-24 w-full" role="img" aria-label={`Σε ${count(more, "ημέρα", "ημέρες")} από τις ${days.length} βιάστηκαν περισσότερο οι αγοραστές`}>
        <line x1="0" x2="300" y1="40" y2="40" stroke="var(--color-ink-600)" vectorEffect="non-scaling-stroke" />
        {days.map((d, i) => {
          if (d == null) return null;
          const h = (Math.abs(d - 50) / far) * 37;
          return <rect key={i} x={i * step + step * 0.15} width={step * 0.7} y={d >= 50 ? 40 - h : 40} height={Math.max(h, 0.8)} fill={d >= 50 ? "var(--color-gain)" : "var(--color-loss)"} />;
        })}
      </svg>
      <div className="mt-1 flex justify-between text-[11px] text-ink-400">
        <span>{shortDay(first.toISOString().slice(0, 10))}</span>
        <span>πάνω: αγοραστές · κάτω: πωλητές</span>
        <span>{shortDay(until)}</span>
      </div>
    </div>
  );
}

export function flowText(f: Pick<Flow, "pressure" | "trades" | "trade_ratio">): string {
  const who = { buyers: "Οι αγοραστές βιάζονται περισσότερο από το συνηθισμένο.", sellers: "Οι πωλητές βιάζονται περισσότερο από το συνηθισμένο.", usual: "Αγοραστές και πωλητές είναι στα συνηθισμένα τους." }[f.pressure];
  const size = { bigger: "Οι συναλλαγές είναι μεγαλύτερες από το συνηθισμένο.", smaller: "Οι συναλλαγές είναι μικρότερες από το συνηθισμένο.", usual: "Οι συναλλαγές έχουν το συνηθισμένο μέγεθος." }[f.trades];
  return `${who} ${size}`;
}
