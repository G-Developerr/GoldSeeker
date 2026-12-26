"use client";

import { type MouseEvent, type ReactNode, useState } from "react";
import { download, fetchFile, NoFile, saveByMenu, savesByMenu } from "@/lib/save";
import { PHONE } from "@/lib/where";

/** A link that saves a file, on every device. */
export function SaveLink({ href, className, children }: { href: string; className?: string; children: ReactNode }) {
  const [ready, setReady] = useState<{ href: string; file: File } | null>(null);
  const [state, setState] = useState<"idle" | "busy" | "failed">("idle");
  const file = ready?.href === href ? ready.file : null;

  async function save(e: MouseEvent) {
    if (!PHONE && !savesByMenu()) return; // an ordinary download
    e.preventDefault();
    if (state === "busy") return;
    setState("busy");
    try {
      const f = file ?? (await fetchFile(href));
      setReady((savesByMenu() ? await saveByMenu(f) : download(f)) ? null : { href, file: f });
      setState("idle");
    } catch (x) {
      setReady(null);
      setState("failed");
      if (x instanceof NoFile && x.told) window.alert(x.told);
    }
  }

  return (
    <a href={href} className={className} onClick={(e) => void save(e)} aria-busy={state === "busy"}>
      {state === "busy" ? "Ετοιμάζω…" : file ? "Έτοιμο, πάτα ξανά" : state === "failed" ? "Δεν έγινε, πάτα ξανά" : children}
    </a>
  );
}
