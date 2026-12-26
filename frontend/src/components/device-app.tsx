"use client";

import { useEffect, useState } from "react";
import { listenForInstall } from "@/lib/device";
import { PHONE } from "@/lib/where";

const STAYS_MS = 6000;

/**
 * Two things every page needs on a phone or tablet:
 * - the program's own files stay on the device (never the data), so that it opens fast,
 * - the small explanations that a mouse shows on hover open with a tap.
 */
export function DeviceApp() {
  const [tip, setTip] = useState<string | null>(null);

  useEffect(() => {
    if (!PHONE && window.location.protocol === "https:" && "serviceWorker" in navigator)
      navigator.serviceWorker.register("/sw.js", { updateViaCache: "none" }).catch(() => undefined);
    return listenForInstall();
  }, []);

  useEffect(() => {
    let timer = 0;
    function tapped(e: MouseEvent) {
      window.clearTimeout(timer);
      const target = e.target instanceof Element ? e.target : null;
      const touch = (e as PointerEvent).pointerType === "touch";
      const el = touch && !target?.closest("a, button, input, select, textarea, summary, label") ? target?.closest("main [title]") : null;
      const text = el?.getAttribute("title") || null;
      setTip(text);
      if (text) timer = window.setTimeout(() => setTip(null), STAYS_MS);
    }
    document.addEventListener("click", tapped);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("click", tapped);
    };
  }, []);

  if (!tip) return null;
  return (
    <div
      key={tip}
      role="status"
      className="no-print fixed inset-x-4 animate-rise bottom-[calc(4.5rem+env(safe-area-inset-bottom))] z-30 mx-auto max-w-md whitespace-pre-line rounded-xl border border-ink-600 bg-ink-850 px-4 py-3 text-sm text-ink-100 shadow-2xl"
    >
      {tip}
    </div>
  );
}
