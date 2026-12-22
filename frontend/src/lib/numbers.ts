/**
 * Parse an amount typed the Greek way into the API's canonical form ("1234.56").
 *
 * "1.200" → "1200" (dot as thousands separator), "1.200,50" → "1200.50",
 * "12,5" → "12.5", "1.5" → "1.5", "70ευρώ" / "€70" / "70 euro" → "70".
 * Anything else is passed through unchanged so the server can reject it, never
 * silently turned into a different number.
 */
const CURRENCY = /€|eur(?:os?)?|ευρ(?:ώ|ω|ο|α)?/gi;

export function normaliseAmount(raw: string): string {
  const v = raw.trim().replace(CURRENCY, "").replace(/[\s%]/g, "");
  if (v.includes(".") && v.includes(",")) {
    // Both present: the last one is the decimal separator.
    return v.lastIndexOf(",") > v.lastIndexOf(".") ? v.replace(/\./g, "").replace(",", ".") : v.replace(/,/g, "");
  }
  if (/^[1-9]\d{0,2}(\.\d{3})+$/.test(v)) return v.replace(/\./g, "");
  if ((v.match(/,/g) ?? []).length === 1) return v.replace(",", ".");
  return v;
}

/**
 * The other way round: an API value ("1.234000", 0.0000001) as text for an amount box ("1,234",
 * "0,0000001"). Always a decimal comma, so normaliseAmount never reads it as thousands.
 */
export function toAmountText(v: string | number | null | undefined): string {
  if (v === null || v === undefined || v === "") return "";
  let s = String(v);
  if (/e/i.test(s)) s = new Intl.NumberFormat("en-US", { useGrouping: false, maximumSignificantDigits: 15 }).format(Number(s));
  if (s.includes(".")) s = s.replace(/0+$/, "").replace(/\.$/, "");
  return s.replace(".", ",");
}

/**
 * Read an amount box: empty → null, a valid amount → canonical text for the API, anything else →
 * undefined (tell the user, never send it as "nothing"). Zero counts only with `allowZero`.
 */
export function readAmount(raw: string, allowZero = false): string | null | undefined {
  if (raw.trim() === "") return null;
  const v = normaliseAmount(raw);
  if (!/^\d+(\.\d+)?$/.test(v)) return undefined;
  return Number(v) > 0 || allowZero ? v : undefined;
}

/**
 * "1.234" for a coin quantity or price: 1,234 in English apps, 1234 in Greek. Nobody can tell them apart,
 * so the page asks instead of choosing. Returns both ways of writing it without doubt.
 */
export function twoReadings(raw: string): [string, string] | null {
  const m = /^([1-9]\d{0,2})\.(\d{3})$/.exec(raw.trim().replace(CURRENCY, "").trim());
  return m ? [`${m[1]},${m[2]}`, `${m[1]}${m[2]}`] : null;
}
