"use client";

import { useId } from "react";

/** The GoldSeeker mark: the black round "G" of the app icon (desktop/icons/goldseeker-icon.html). */
export function BrandMark({ size = 32, className }: { size?: number; className?: string }) {
  const id = useId().replace(/:/g, "");
  return (
    <svg width={size} height={size} viewBox="0 0 1024 1024" className={className} aria-hidden>
      <defs>
        <linearGradient id={`${id}t`} gradientUnits="userSpaceOnUse" x1="676" y1="374" x2="493" y2="299">
          <stop offset="0" stopColor="#fff" stopOpacity="0" />
          <stop offset="1" stopColor="#fff" />
        </linearGradient>
        <linearGradient id={`${id}b`} gradientUnits="userSpaceOnUse" x1="470" y1="0" x2="644" y2="0">
          <stop offset="0" stopColor="#fff" stopOpacity="0" />
          <stop offset="1" stopColor="#fff" />
        </linearGradient>
      </defs>
      <circle cx="512" cy="512" r="496" fill="#000" />
      <path d="M 675.9 374.4 A 214 214 0 0 0 493.3 298.8" fill="none" stroke={`url(#${id}t)`} strokeWidth="96" />
      <path d="M 493.3 298.8 A 214 214 0 1 0 725.5 526.9" fill="none" stroke="#fff" strokeWidth="96" />
      <rect x="678" y="464" width="96" height="66.9" fill="#fff" />
      <rect x="470" y="464" width="174" height="96" fill={`url(#${id}b)`} />
      <circle cx="512" cy="512" r="490" fill="none" stroke="#fff" strokeWidth="12" />
    </svg>
  );
}
