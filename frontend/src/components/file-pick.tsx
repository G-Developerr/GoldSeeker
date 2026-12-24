"use client";

import { type ReactNode, useState } from "react";
import { cx } from "./ui";

/** Choosing files, in Greek: press it, or drop them on it. The browser's own button speaks the language of the
 * computer and cannot take a file that is dragged next to it. */
export function FilePick({ label, hint, accept, multiple, disabled, onFiles }: {
  label: string;
  hint?: ReactNode;
  /** endings with the dot, such as ".csv" */
  accept: string[];
  multiple?: boolean;
  disabled?: boolean;
  onFiles: (files: File[]) => void;
}) {
  const [over, setOver] = useState(false);
  const [note, setNote] = useState<string | null>(null);

  function take(found: File[]) {
    const good = found.filter((f) => accept.some((a) => f.name.toLowerCase().endsWith(a)));
    const some = multiple ? good : good.slice(0, 1);
    const bad = found.length - good.length;
    setNote(bad ? `${bad === 1 ? "Ένα αρχείο δεν ταιριάζει" : `${bad} αρχεία δεν ταιριάζουν`} εδώ. Δεκτά: ${accept.join(", ")}` : good.length > some.length ? "Πήρα μόνο το πρώτο: ένα αρχείο τη φορά." : null);
    if (some.length) onFiles(some);
  }

  return (
    <div>
      <label
        onDragEnter={(e) => e.preventDefault()}
        onDragOver={(e) => {
          e.preventDefault();
          if (!disabled) setOver(true);
        }}
        onDragLeave={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setOver(false);
        }}
        onDrop={(e) => {
          e.preventDefault();
          setOver(false);
          if (!disabled) take(Array.from(e.dataTransfer.files));
        }}
        className={cx(
          "group flex cursor-pointer items-center gap-3 rounded-lg border border-dashed px-4 py-3.5 transition-colors has-focus-visible:border-gold-400 has-focus-visible:ring-1 has-focus-visible:ring-gold-400",
          disabled ? "cursor-default opacity-60" : "hover:border-gold-500 hover:bg-ink-850",
          over ? "border-gold-400 bg-gold-500/10" : "border-ink-600",
        )}
      >
        <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" className="shrink-0 text-gold-300" aria-hidden>
          <path d="M4 15v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3" />
          <path d="M12 15.5V4.5M8 8.5l4-4 4 4" className={cx("transition-transform duration-300 ease-glide group-hover:-translate-y-0.5", over && "-translate-y-1")} />
        </svg>
        <span className="min-w-0">
          <span className="block text-sm text-ink-100">{label}</span>
          <span className="mt-0.5 block text-xs text-ink-400">{over ? "Άφησέ το εδώ" : <>Πάτα για επιλογή<span className="pointer-coarse:hidden"> ή σύρε {multiple ? "τα αρχεία" : "το αρχείο"} εδώ</span></>}</span>
        </span>
        <input
          type="file"
          className="sr-only"
          accept={accept.join(",")}
          multiple={multiple}
          disabled={disabled}
          onChange={(e) => {
            const found = Array.from(e.target.files ?? []);
            e.target.value = ""; // so that the same file can be chosen again
            take(found);
          }}
        />
      </label>
      {hint && <p className="mt-1 text-xs text-ink-400">{hint}</p>}
      {note && <p role="status" className="mt-1 animate-fade text-xs text-warn">{note}</p>}
    </div>
  );
}
