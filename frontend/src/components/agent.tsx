"use client";

import { useGaze } from "./motion";
import { cx } from "./ui";

/** Fired after the assistant is renamed, so the sidebar updates without a reload. */
export const AGENT_RENAMED = "goldseeker:agent-renamed";

/** The assistant's face: a watchful golden eye that looks around while it searches. The app itself uses BrandMark. */
export function AgentAvatar({ size = 36, pulse = false, thinking = false, className }: { size?: number; pulse?: boolean; thinking?: boolean; className?: string }) {
  const iris = useGaze<SVGGElement>(size >= 30 && !thinking);
  return (
    <span
      className={cx("agent-face relative inline-grid shrink-0 place-items-center rounded-full bg-gradient-to-br from-gold-300 to-gold-600 shadow-[0_0_0_2px_rgba(0,0,0,0.4)]", className)}
      style={{ width: size, height: size }}
      aria-hidden
    >
      <svg width={size * 0.62} height={size * 0.62} viewBox="0 0 24 24" fill="none" className={pulse ? "animate-blink" : undefined}>
        <path d="M2 12c2.6-4.6 6-7 10-7s7.4 2.4 10 7c-2.6 4.6-6 7-10 7s-7.4-2.4-10-7Z" fill="#0b0d12" />
        <g className={thinking ? "animate-look" : undefined}>
          <g ref={iris} className="transition-transform duration-150 ease-out">
            <circle cx="12" cy="12" r="4.2" fill="#e8c35a" />
            <circle cx="12" cy="12" r="2" fill="#0b0d12" />
            <circle cx="13.3" cy="10.7" r="0.9" fill="#fff" />
          </g>
        </g>
      </svg>
      {pulse && <span className="absolute -right-0.5 -top-0.5 h-2.5 w-2.5 rounded-full border-2 border-ink-900 bg-gain" />}
    </span>
  );
}

export const BRAIN_LABEL: Record<string, string> = {
  local: "Δωρεάν (δεδομένα εφαρμογής)",
  ollama: "Ollama (τοπικό, δωρεάν)",
  claude: "Claude",
};
