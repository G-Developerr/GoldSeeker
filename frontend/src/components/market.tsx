import { ASSET_STATUS, WAITS_FOR_BTC } from "@/lib/labels";
import { Badge } from "./ui";

export function StatusBadge({ s, reasons, waitsForBtc = !!reasons?.some((r) => r.startsWith("btc_")) }: { s: string | null; reasons?: string[]; waitsForBtc?: boolean }) {
  if (!s) return <span className="text-ink-400">—</span>;
  const meta = s === "WAIT FOR CONFIRMATION" && waitsForBtc ? WAITS_FOR_BTC : ASSET_STATUS[s];
  return (
    <span title={meta?.text}>
      <Badge tone={meta?.tone ?? "default"}>{meta?.label ?? s}</Badge>
    </span>
  );
}

/** Green for gains, red for losses. */
export function changeTone(v: number | null | undefined): string {
  if (v === null || v === undefined) return "";
  const shown = Math.round(v * 10) / 10; // as `change` writes it: "0%" is neither green nor red
  return shown > 0 ? "text-gain" : shown < 0 ? "text-loss" : "";
}
