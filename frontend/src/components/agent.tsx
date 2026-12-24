"use client";

import { useRef } from "react";
import { useAlive, useGaze } from "./motion";
import { cx } from "./ui";

/** Fired after the assistant is renamed, so the sidebar updates without a reload. */
export const AGENT_RENAMED = "goldseeker:agent-renamed";

/** The assistant's face: a watchful golden eye. It is the same drawing always; what moves is what an eye moves.
 * It blinks now and then, follows the mouse, looks around while something is being searched (`thinking`) and
 * narrows for a moment when it has an answer (`glad`). `still`: one of many on the page, it only sits there.
 * The app itself uses BrandMark. */
export function AgentAvatar({ size = 36, pulse = false, thinking = false, glad = false, still = false, className }: { size?: number; pulse?: boolean; thinking?: boolean; glad?: boolean; still?: boolean; className?: string }) {
  const lids = useRef<SVGSVGElement>(null);
  const roam = useRef<SVGGElement>(null);
  const iris = useGaze<SVGGElement>(size >= 24 && !thinking && !still);
  useAlive(lids, roam, !still && size >= 22, thinking);
  return (
    <span
      className={cx("agent-face relative inline-grid shrink-0 place-items-center rounded-full bg-gradient-to-br from-gold-300 to-gold-600 shadow-[0_0_0_2px_rgba(0,0,0,0.4)]", thinking && "agent-thinking", glad && "agent-glad", className)}
      style={{ width: size, height: size }}
      aria-hidden
    >
      {thinking && <span className="absolute inset-0 animate-ping-soft rounded-full bg-gold-500/40" />}
      <span className="agent-shine absolute inset-0 overflow-hidden rounded-full"><span /></span>
      <svg ref={lids} width={size * 0.62} height={size * 0.62} viewBox="0 0 24 24" fill="none" className="relative">
        <path d="M2 12c2.6-4.6 6-7 10-7s7.4 2.4 10 7c-2.6 4.6-6 7-10 7s-7.4-2.4-10-7Z" fill="#0b0d12" />
        <g className={thinking ? "animate-look" : undefined}>
          <g ref={roam}>
            <g ref={iris} className="transition-transform duration-150 ease-out">
              <circle cx="12" cy="12" r="4.2" fill="#e8c35a" />
              <circle cx="12" cy="12" r="2" fill="#0b0d12" className="agent-pupil" />
              <circle cx="13.3" cy="10.7" r="0.9" fill="#fff" />
            </g>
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
