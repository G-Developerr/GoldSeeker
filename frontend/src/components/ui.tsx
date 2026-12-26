"use client";

import { createContext, useContext, useState, type ComponentProps, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes } from "react";

export function cx(...c: (string | false | null | undefined)[]) {
  return c.filter(Boolean).join(" ");
}

/** The ✕ of the card around it (tuck.tsx): drawn once, never by a card inside the card. */
export const CardClose = createContext<ReactNode>(null);

export function Card({
  title,
  subtitle,
  actions,
  children,
  className,
}: {
  title?: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  const close = useContext(CardClose);
  return (
    <section className={cx("enter min-w-0 rounded-xl border border-ink-700 bg-ink-900/80 p-4 sm:p-5", className)}>
      {(title || actions || close) && (
        <header className="mb-4 flex flex-wrap items-start justify-between gap-x-4 gap-y-3 sm:flex-nowrap">
          <div className="min-w-0 flex-1 basis-40 sm:flex-initial sm:basis-auto">
            {title && <h2 className="text-sm font-semibold tracking-wide text-ink-100">{title}</h2>}
            {subtitle && <p className="mt-0.5 text-xs text-ink-400">{subtitle}</p>}
          </div>
          {close ? <div className="-mr-1.5 -mt-1 flex shrink-0 items-center gap-2">{actions}{close}</div> : actions}
        </header>
      )}
      {close ? <CardClose.Provider value={null}>{children}</CardClose.Provider> : children}
    </section>
  );
}

export function Stat({
  label,
  value,
  hint,
  tone = "default",
}: {
  label: string;
  value: ReactNode;
  hint?: ReactNode;
  tone?: "default" | "gold" | "gain" | "loss" | "warn";
}) {
  const color = {
    default: "text-ink-100",
    gold: "text-gold-400",
    gain: "text-gain",
    loss: "text-loss",
    warn: "text-warn",
  }[tone];
  return (
    <div className="enter min-w-0 rounded-xl border border-ink-700 bg-ink-900/80 p-3 sm:p-4">
      <div className="text-[11px] uppercase tracking-wide text-ink-400 [overflow-wrap:anywhere] sm:text-xs sm:tracking-wider">{label}</div>
      <div className={cx("mt-1.5 text-lg font-semibold tabular-nums [overflow-wrap:anywhere] sm:text-2xl", color)}>{value}</div>
      {hint && <div className="mt-1 text-xs text-ink-400">{hint}</div>}
    </div>
  );
}

export function Button({
  variant = "primary",
  className,
  ...props
}: ComponentProps<"button"> & { variant?: "primary" | "ghost" | "danger" }) {
  const styles = {
    primary: "bg-gold-500 text-ink-950 hover:bg-gold-400 disabled:bg-ink-700 disabled:text-ink-400",
    ghost: "border border-ink-600 text-ink-100 enabled:hover:border-gold-500 enabled:hover:text-gold-300 disabled:border-ink-700 disabled:text-ink-500",
    danger: "border border-loss/60 text-loss enabled:hover:bg-loss/10 disabled:opacity-50",
  }[variant];
  return (
    <button
      {...props}
      className={cx(
        "inline-flex items-center justify-center gap-2 rounded-lg px-3.5 py-2 pointer-coarse:min-h-10 text-sm font-medium enabled:active:scale-[0.97] disabled:cursor-not-allowed",
        styles,
        className,
      )}
    />
  );
}

// Width is separate so a caller's `w-40` wins over the default full width.
const fieldWidth = (className?: string) => (/(^|\s)w-/.test(className ?? "") ? "" : "w-full");
const fieldBase =
  "rounded-lg border border-ink-600 bg-ink-850 px-3 py-2 text-sm pointer-coarse:min-h-10 text-ink-100 placeholder:text-ink-400 focus:border-gold-500 focus:outline-none";

export function Input(props: InputHTMLAttributes<HTMLInputElement>) {
  return <input {...props} className={cx(fieldBase, fieldWidth(props.className), props.className)} />;
}

type Typed = Omit<InputHTMLAttributes<HTMLInputElement>, "type" | "value" | "onChange" | "maxLength"> & { value: string; onType: (text: string) => void };

/** The 6 digits of the authenticator. It shows them as «123 456»: only the digits stay, so none is cut off. */
export function CodeInput({ onType, ...props }: Typed) {
  return <Input inputMode="numeric" autoComplete="one-time-code" {...props} onChange={(e) => onType(e.target.value.replace(/\D/g, "").slice(0, 6))} />;
}

/** A password that can be looked at while it is typed, with a word when the keyboard is on Greek. */
export function PasswordInput({ onType, className, ...props }: Typed) {
  const [seen, setSeen] = useState(false);
  return (
    <>
      <span className="relative block">
        <Input autoCapitalize="none" autoCorrect="off" spellCheck={false} {...props} type={seen ? "text" : "password"} className={cx("pr-11", className)} onChange={(e) => onType(e.target.value)} />
        <button
          type="button"
          aria-label="Δείξε τι γράφω"
          aria-pressed={seen}
          className="absolute inset-y-0 right-0 grid w-10 place-items-center text-ink-400 hover:text-gold-300"
          onClick={() => setSeen(!seen)}
        >
          <svg viewBox="0 0 24 24" className="h-4.5 w-4.5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
            <path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12Z" />
            <circle cx="12" cy="12" r="2.8" />
            {!seen && <path d="M4 20 20 4" />}
          </svg>
        </button>
      </span>
      {/[\u0370-\u03ff\u1f00-\u1fff]/.test(props.value) && (
        <span role="status" className="mt-1 block text-xs text-warn">Γράφεις με ελληνικά γράμματα. Αν δεν το θέλεις, άλλαξε το πληκτρολόγιο σε αγγλικά.</span>
      )}
    </>
  );
}

export function Select(props: SelectHTMLAttributes<HTMLSelectElement>) {
  return <select {...props} className={cx(fieldBase, fieldWidth(props.className), props.className)} />;
}

export function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <label className="block">
      <span className="mb-1 block text-xs font-medium text-ink-300">{label}</span>
      {children}
      {hint && <span className="mt-1 block text-xs text-ink-400">{hint}</span>}
    </label>
  );
}

export function Badge({
  children,
  tone = "default",
}: {
  children: ReactNode;
  tone?: "default" | "gold" | "gain" | "loss" | "warn";
}) {
  const styles = {
    default: "border-ink-600 text-ink-300",
    gold: "border-gold-600 text-gold-300",
    gain: "border-gain/50 text-gain",
    loss: "border-loss/50 text-loss",
    warn: "border-warn/50 text-warn",
  }[tone];
  return (
    <span className={cx("inline-flex max-w-full shrink-0 items-center rounded-full border px-2 py-0.5 text-[11px] font-medium", styles)}>
      {children}
    </span>
  );
}

export function Alert({ tone, children }: { tone: "info" | "warning" | "critical" | "success"; children: ReactNode }) {
  const styles = {
    info: "border-ink-600 bg-ink-850 text-ink-200",
    warning: "border-warn/40 bg-warn/5 text-warn",
    critical: "border-loss/40 bg-loss/5 text-loss",
    success: "border-gain/40 bg-gain/5 text-gain",
  }[tone];
  // Read out by screen readers when it appears: a refusal at once, a success after what is being said.
  const role = tone === "critical" ? "alert" : tone === "success" ? "status" : undefined;
  return (
    <div role={role} className={cx("relative animate-fade whitespace-pre-line rounded-lg border px-3.5 py-2.5 text-sm", tone === "success" && "flex items-start gap-2.5", styles)}>
      {tone === "critical" && <span aria-hidden className="pointer-events-none absolute -inset-px animate-heed rounded-lg border-2 border-loss/70" />}
      {tone === "success" ? <><DrawnCheck className="mt-px" /><div className="min-w-0 flex-1">{children}</div></> : children}
    </div>
  );
}

export function ProgressBar({ value, max, label = "Πρόοδος" }: { value: number; max: number; label?: string }) {
  const pct = max > 0 ? Math.min(100, Math.max(0, (value / max) * 100)) : 0;
  return (
    <div className="h-2 w-full overflow-hidden rounded-full bg-ink-700" role="progressbar" aria-label={label} aria-valuenow={Math.round(pct)} aria-valuemin={0} aria-valuemax={100}>
      <div className="h-full origin-left animate-grow rounded-full bg-gold-500" style={{ width: `${pct}%` }} />
    </div>
  );
}

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: string; actions?: ReactNode }) {
  return (
    <div className="enter mb-6 flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="text-xl font-semibold text-ink-100">{title}</h1>
        {subtitle && <p className="mt-1 text-sm text-ink-400">{subtitle}</p>}
      </div>
      {actions}
    </div>
  );
}

/** "Done": a check mark that is drawn. */
export function DrawnCheck({ size = 18, className }: { size?: number; className?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className={cx("shrink-0", className)} aria-hidden>
      <circle cx="10" cy="10" r="8" opacity="0.3" strokeWidth="1.5" />
      <path d="M6 10.4l2.7 2.7L14.2 7.4" pathLength={1} strokeDasharray="1" className="animate-draw" />
    </svg>
  );
}

/** On or off, with a knob that slides. */
export function Switch({ on, label, busy, onChange }: { on: boolean; label: string; busy?: boolean; onChange: (on: boolean) => void }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      disabled={busy}
      onClick={() => onChange(!on)}
      className={cx("inline-flex h-7 min-h-0! w-12 shrink-0 items-center rounded-full border p-0.5 disabled:opacity-60", on ? "border-gold-500 bg-gold-500/25" : "border-ink-600 bg-ink-800")}
    >
      <span aria-hidden className={cx("h-5 w-5 rounded-full transition-[translate,background-color] duration-300 ease-glide", on ? "translate-x-5 bg-gold-400" : "bg-ink-400")} />
    </button>
  );
}

export function Spinner() {
  return <div className="spinner h-5 w-5 shrink-0 rounded-full border-2 border-ink-600 border-t-gold-500" aria-label="Φόρτωση" />;
}
