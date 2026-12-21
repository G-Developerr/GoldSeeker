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
