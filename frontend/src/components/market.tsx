import { ASSET_STATUS } from "@/lib/labels";
import { Badge } from "./ui";

export function StatusBadge({ s }: { s: string | null }) {
  if (!s) return <span className="text-ink-400">—</span>;
  const meta = ASSET_STATUS[s];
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
