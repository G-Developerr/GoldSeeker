import { Input } from "./ui";
import { normaliseAmount } from "@/lib/numbers";

export function MoneyInput({ value, onChange, placeholder }: { value: string | null; onChange: (v: string) => void; placeholder?: string }) {
  const raw = value ?? "";
  const invalid = raw.trim() !== "" && !/^\d+(\.\d{1,2})?$/.test(normaliseAmount(raw));
  return (
    <div>
      <Input
        inputMode="decimal"
        value={raw}
        placeholder={placeholder ?? "0"}
        aria-invalid={invalid}
        className={invalid ? "border-loss/70 focus:border-loss" : undefined}
        onChange={(e) => onChange(e.target.value)}
      />
      {invalid && <p className="mt-1 text-[11px] text-loss">Μόνο αριθμός, π.χ. 70 ή 70,50</p>}
    </div>
  );
}

/** One box of a row: its name is visible on a phone, where the column titles are hidden, and always read aloud. */
export function Cell({ label, span, children }: { label: string; span: string; children: React.ReactNode }) {
  return (
    <label className={`block ${span}`}>
      <span className="mb-1 block text-xs text-ink-400 sm:sr-only">{label}</span>
      {children}
    </label>
  );
}

export function Rows<T>({
  items,
  onChange,
  blank,
  render,
  headers,
}: {
  items: T[];
  onChange: (items: T[]) => void;
  blank: T;
  render: (item: T, update: (patch: Partial<T>) => void) => React.ReactNode;
  /** Column titles shown above the rows (labels stay visible after typing). */
  headers?: { label: string; span: string }[];
}) {
  return (
    <div className="space-y-2">
      {headers && items.length > 0 && (
        <div className="hidden gap-2 text-[11px] font-medium uppercase tracking-wide text-ink-400 sm:grid sm:grid-cols-12">
          {headers.map((h) => (
            <div key={h.label} className={h.span}>
              {h.label}
            </div>
          ))}
        </div>
      )}
      {items.map((it, idx) => (
        <div key={idx} className="grid gap-2 sm:grid-cols-12 sm:items-center">
          {render(it, (patch) => onChange(items.map((x, i) => (i === idx ? { ...x, ...patch } : x))))}
          <button
            type="button"
            onClick={() => onChange(items.filter((_, i) => i !== idx))}
            className="justify-self-start rounded-lg px-2 py-1 text-xs text-ink-400 hover:text-loss pointer-coarse:min-w-11 pointer-coarse:text-base sm:col-span-1 sm:justify-self-end"
            aria-label="Αφαίρεση"
          >
            ✕
          </button>
        </div>
      ))}
      <button type="button" onClick={() => onChange([...items, blank])} className="text-xs text-gold-400 hover:underline">
        + Προσθήκη
      </button>
    </div>
  );
}
