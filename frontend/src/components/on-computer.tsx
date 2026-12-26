import type { ReactNode } from "react";
import { PHONE } from "@/lib/where";

/** What is set only on the computer: keys, passwords, money with others, long work. On the phone one line says so. */
export function OnComputer({ what, children }: { what?: string; children: ReactNode }) {
  if (!PHONE) return children;
  return what ? <p className="text-xs text-ink-400">{what}</p> : null;
}
