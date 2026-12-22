"use client";

import { useRouter } from "next/navigation";
import { type KeyboardEvent, useEffect, useRef, useState } from "react";
import { get } from "@/lib/api";
import { handOver } from "@/lib/ask";
import { AgentAvatar } from "./agent";
import { NAV } from "./nav";
import { cx } from "./ui";

type Coin = { coingecko_id: string; symbol: string; name: string };
type Hit = { key: string; title: string; hint: string; icon?: string; ask?: string; href: string };

const PAGES = NAV.flatMap((g) => g.items.map((it) => ({ ...it, group: g.group })));

/** Lower case, no accents, final ς as σ: "Ημερολόγιο" and "ημερολογιο" are the same search. */
const fold = (s: string) => s.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/ς/g, "σ").trim();

function search(text: string, coins: Coin[], agent: string): Hit[] {
  const q = fold(text);
  if (!q) return PAGES.slice(0, 6).map((p) => ({ key: p.href, title: p.label, hint: p.group, icon: p.icon, href: p.href }));
  const words = q.split(/\s+/);
  const rank = (title: string, extra: string) => {
    const [t, all] = [fold(title), `${fold(title)} ${fold(extra)}`];
    if (t.startsWith(q)) return 0;
    if (words.every((w) => all.split(/[\s/&·]+/).some((x) => x.startsWith(w)))) return 1;
    return words.every((w) => w.length > 2 && all.includes(w)) ? 2 : -1;
  };
  const pages = PAGES.map((p) => ({ p, r: rank(p.label, p.words) })).filter((x) => x.r >= 0).sort((a, b) => a.r - b.r).slice(0, 5);
  const found = coins
    .map((c) => ({ c, r: fold(c.symbol) === q ? -1 : fold(c.symbol).startsWith(q) || fold(c.name).startsWith(q) ? 0 : 9 }))
    .filter((x) => x.r < 9)
    .sort((a, b) => a.r - b.r)
    .slice(0, 5);
  const coinHits = found.map(({ c }) => ({ key: c.coingecko_id, title: `${c.symbol} · ${c.name}`, hint: "Νόμισμα", href: `/asset?id=${encodeURIComponent(c.coingecko_id)}` }));
  const pageHits = pages.map(({ p }) => ({ key: p.href, title: p.label, hint: p.group, icon: p.icon, href: p.href }));
  const ask: Hit = { key: "ask", title: text.trim(), hint: `Ρώτα: ${agent}`, ask: text.trim(), href: "/agent" };
  const exact = found.some((x) => x.r === -1);
  // A sentence is a question; one or two words are more likely a page or a coin.
  if (words.length > 2 || /[;?]$/.test(text.trim())) return [ask, ...coinHits, ...pageHits];
  return exact ? [...coinHits, ...pageHits, ask] : [...pageHits, ...coinHits, ask];
}

/** Search for a page or a coin, or ask the assistant, from anywhere (Ctrl+K). */
export function Palette({ agentName, onClose }: { agentName: string; onClose: () => void }) {
  const router = useRouter();
  const [text, setText] = useState("");
  const [at, setAt] = useState(0);
  const [coins, setCoins] = useState<Coin[]>([]);
  const input = useRef<HTMLInputElement>(null);
  const hits = search(text, coins, agentName);

  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    input.current?.focus();
    // Without the list the search still finds pages and asks the assistant.
    get<{ assets: Coin[] }>("/api/market/overview").then((r) => setCoins(r.assets)).catch(() => undefined);
    return () => before?.focus();
  }, []);

  function go(h: Hit | undefined) {
    if (!h) return;
    if (h.ask) handOver(h.ask);
    onClose();
    router.push(h.href);
  }

  function onKey(e: KeyboardEvent) {
    if (e.nativeEvent.isComposing) return;
    if (e.key === "Escape") onClose();
    else if (e.key === "ArrowDown") setAt((i) => (i + 1) % hits.length);
    else if (e.key === "ArrowUp") setAt((i) => (i - 1 + hits.length) % hits.length);
    else if (e.key === "Enter") go(hits[at]);
    else if (e.key !== "Tab") return;
    e.preventDefault();
  }

  return (
    <div className="no-print fixed inset-0 z-50 flex animate-fade items-start justify-center bg-black/70 px-4 pt-[12vh]" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div role="dialog" aria-modal="true" aria-label="Αναζήτηση" onKeyDown={onKey} className="w-full max-w-xl animate-pop overflow-hidden rounded-2xl border border-ink-600 bg-ink-900 shadow-2xl">
        <input
          ref={input}
          role="combobox"
          aria-expanded="true"
          aria-controls="palette-hits"
          aria-activedescendant={hits.length ? `palette-${at}` : undefined}
          aria-label="Σελίδα, νόμισμα ή ερώτηση"
          value={text}
          maxLength={2000}
          onChange={(e) => {
            setText(e.target.value);
            setAt(0);
          }}
          placeholder="Σελίδα, νόμισμα ή ερώτηση…"
          className="w-full border-b border-ink-700 bg-transparent px-5 py-4 text-base text-ink-100 placeholder:text-ink-400 focus:outline-none"
        />
        <ul id="palette-hits" role="listbox" className="max-h-[50vh] overflow-y-auto p-2">
          {hits.map((h, i) => (
            <li
              key={h.key}
              id={`palette-${i}`}
              role="option"
              aria-selected={i === at}
              onMouseEnter={() => setAt(i)}
              onClick={() => go(h)}
              className={cx("flex cursor-pointer items-center gap-3 rounded-lg px-3 py-2 text-sm", i === at ? "bg-gold-500/10 text-gold-300" : "text-ink-200")}
            >
              {h.ask ? <AgentAvatar size={20} /> : h.icon ? <NavIcon d={h.icon} /> : <span className="grid h-5 w-5 place-items-center text-gold-400">●</span>}
              <span className="min-w-0 flex-1 truncate">{h.title}</span>
              <span className="shrink-0 text-xs text-ink-400">{h.hint}</span>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}

export function NavIcon({ d }: { d: string }) {
  return (
    <svg width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" className="shrink-0" aria-hidden>
      <path d={d} />
    </svg>
  );
}
