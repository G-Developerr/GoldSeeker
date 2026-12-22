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

const big = new Intl.NumberFormat("el-GR", { style: "currency", currency: "EUR", notation: "compact", maximumFractionDigits: 2 });
const small = new Intl.NumberFormat("el-GR", { style: "currency", currency: "EUR", maximumSignificantDigits: 4 });
const num1 = new Intl.NumberFormat("el-GR", { maximumFractionDigits: 1 });

/** Asset prices: enough precision for small-cap coins (0,0001234 €). */
export function price(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  return Math.abs(v) >= 1 ? eur.format(v) : small.format(v);
}

/** Market caps and volumes: 1,5 τρισ. € */
export function compactMoney(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  return big.format(v);
}

/** Signed change: +3,2% */
export function change(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  const r = Math.round(v * 10) / 10 || 0; // never "-0%" or "+0%" for a change that rounds to nothing
  return `${r > 0 ? "+" : ""}${num1.format(r)}%`;
}

export function number1(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  return num1.format(v);
}

/** "2026-03-27" → "27/03/26" (a calendar day, no time zone maths). */
export function shortDay(iso: string): string {
  const [y, m, d] = iso.slice(0, 10).split("-");
  return d && m && y ? `${d}/${m}/${y.slice(2)}` : iso;
}
