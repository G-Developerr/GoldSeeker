const eur = new Intl.NumberFormat("el-GR", { style: "currency", currency: "EUR" });
const pct = new Intl.NumberFormat("el-GR", { maximumFractionDigits: 2 });
const dt = new Intl.DateTimeFormat("el-GR", {
  timeZone: "Europe/Athens",
  dateStyle: "short",
  timeStyle: "short",
});

export function money(v: string | number | null | undefined): string {
  if (v === null || v === undefined || v === "") return "—";
  const n = typeof v === "number" ? v : Number(v);
  return Number.isFinite(n) ? eur.format(n) : "—";
}

/** `fraction` true when the value is 0..1 (e.g. "0.015" -> 1,5%). */
export function percent(v: string | number | null | undefined, fraction = false): string {
  if (v === null || v === undefined || v === "") return "—";
  const n = Number(v) * (fraction ? 100 : 1);
  return Number.isFinite(n) ? `${pct.format(n)}%` : "—";
}

/** Dates are stored in UTC and shown in Athens time. */
export function athens(iso: string | null | undefined): string {
  if (!iso) return "—";
  return dt.format(new Date(iso));
}
