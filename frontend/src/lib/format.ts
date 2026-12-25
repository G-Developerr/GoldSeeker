const eur = new Intl.NumberFormat("el-GR", { style: "currency", currency: "EUR" });
const pct = new Intl.NumberFormat("el-GR", { maximumFractionDigits: 2 });
const dt = new Intl.DateTimeFormat("el-GR", {
  timeZone: "Europe/Athens",
  day: "2-digit", // 03/12/26 and not 3/12/26: the dates of a list line up
  month: "2-digit",
  year: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23", // «12:20 π.μ.» was read as noon
});

/** What rounds to nothing is 0: never "-0,00 €" or "-0%". */
const flat = (n: number, decimals: number) => (Math.abs(n) * 10 ** decimals < 0.5 ? 0 : n);

/** «1 μέτρηση», «5 μετρήσεις». */
export function count(n: number, one: string, many: string): string {
  return `${n} ${Math.abs(n) === 1 ? one : many}`;
}

/** +1, 0 or -1 of an amount as it is shown, to the cent: "0,00 €" is never green or red. */
export function sign(v: string | number | null | undefined): -1 | 0 | 1 {
  const n = flat(Number(v ?? 0), 2);
  return n > 0 ? 1 : n < 0 ? -1 : 0;
}

export function money(v: string | number | null | undefined): string {
  if (v === null || v === undefined || v === "") return "—";
  const n = typeof v === "number" ? v : Number(v);
  return Number.isFinite(n) ? eur.format(flat(n, 2)) : "—";
}

/** A result in euro: a gain carries its plus. */
export const signed = (v: string | number | null): string => `${sign(v) > 0 ? "+" : ""}${money(v)}`;

/** Money that was really spent: an amount under a cent is shown, never as 0,00 €. */
export function spent(v: string | number | null | undefined): string {
  const n = Number(v ?? NaN);
  if (!(n > 0 && n < 1)) return money(v);
  return new Intl.NumberFormat("el-GR", { style: "currency", currency: "EUR", minimumFractionDigits: 2, maximumFractionDigits: 4 }).format(n);
}

/** `fraction` true when the value is 0..1 (e.g. "0.015" -> 1,5%). */
export function percent(v: string | number | null | undefined, fraction = false): string {
  if (v === null || v === undefined || v === "") return "—";
  const n = Number(v) * (fraction ? 100 : 1);
  return Number.isFinite(n) ? `${pct.format(flat(n, 2))}%` : "—";
}

/** Dates are stored in UTC and shown in Athens time. */
export function athens(iso: string | null | undefined): string {
  if (!iso) return "—";
  return dt.format(new Date(iso));
}

const big = new Intl.NumberFormat("el-GR", { style: "currency", currency: "EUR", notation: "compact", maximumFractionDigits: 2 });
const small = new Intl.NumberFormat("el-GR", { style: "currency", currency: "EUR", maximumSignificantDigits: 4 });
const single = new Intl.NumberFormat("el-GR", { style: "currency", currency: "EUR", minimumFractionDigits: 2, maximumFractionDigits: 4 });
const num1 = new Intl.NumberFormat("el-GR", { maximumFractionDigits: 1 });

/** Asset prices: enough precision for small-cap coins (0,0001234 €) and for a level of 1,2345 €. */
export function price(v: string | number | null | undefined): string {
  if (v === null || v === undefined || v === "") return "—";
  const n = Number(v);
  if (!Number.isFinite(n)) return "—";
  return (Math.abs(n) >= 10 ? eur : Math.abs(n) >= 1 ? single : small).format(n);
}

const qty = new Intl.NumberFormat("el-GR", { maximumFractionDigits: 12 });

/** Coin quantities, every digit kept: "1234.5" → "1.234,5". */
export function quantity(v: string | number | null | undefined): string {
  if (v === null || v === undefined || v === "") return "—";
  const n = Number(v);
  return Number.isFinite(n) ? qty.format(n) : "—";
}

/** Plain Greek number with up to `max` decimals (at least `min`): 0.2134 → "0,213". */
export function number(v: string | number | null | undefined, max = 2, min = 0): string {
  if (v === null || v === undefined || v === "") return "—";
  const n = Number(v);
  return Number.isFinite(n) ? new Intl.NumberFormat("el-GR", { maximumFractionDigits: max, minimumFractionDigits: min }).format(flat(n, max)) : "—";
}

/** Market caps and volumes: 1,5 τρισ. € */
export function compactMoney(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  return big.format(v);
}

/** Signed change: +3,2% */
/** The same for figures a source gives in dollars. */
export function compactDollars(v: number | null | undefined): string {
  return compactMoney(v).replace("€", "$");
}

export function change(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  const r = Math.round(v * 10) / 10 || 0; // never "-0%" or "+0%" for a change that rounds to nothing
  return `${r > 0 ? "+" : ""}${num1.format(r)}%`;
}

export function number1(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  return num1.format(flat(v, 1));
}

/** "2026-03-27" → "27/03/26" (a calendar day, no time zone maths). */
export function shortDay(iso: string): string {
  const [y, m, d] = iso.slice(0, 10).split("-");
  return d && m && y ? `${d}/${m}/${y.slice(2)}` : iso;
}

const athensParts = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Europe/Athens",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

/** Athens wall time of an instant, as "2026-03-27T14:05" (what a datetime-local box takes). */
export function athensLocal(at: Date): string {
  const p = Object.fromEntries(athensParts.formatToParts(at).map((x) => [x.type, x.value]));
  return `${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}`;
}

/** The reverse: Athens wall time from a datetime-local box → UTC ISO, or null if it is not a date. */
export function athensToIso(local: string): string | null {
  const wall = Date.parse(`${local}Z`);
  if (!Number.isFinite(wall)) return null;
  const offset = (utc: number) => Date.parse(`${athensLocal(new Date(utc))}Z`) - Math.floor(utc / 60000) * 60000;
  // Second pass: the first guess can sit on the other side of a daylight-saving change.
  const guess = wall - offset(wall);
  return new Date(wall - offset(guess)).toISOString();
}
