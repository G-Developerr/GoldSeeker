"use client";

import { athensLocal } from "@/lib/format";
import { cx, Input, Select } from "./ui";

const two = (n: number) => String(n).padStart(2, "0");

/** Said next to every hour: Windows' own box writes πμ/μμ, and 12:20 πμ is after midnight, not noon. */
export function partOfDay(h: number): string {
  if (h < 5) return "μετά τα μεσάνυχτα";
  if (h < 12) return "το πρωί";
  if (h < 15) return "το μεσημέρι";
  if (h < 20) return "το απόγευμα";
  return "το βράδυ";
}

/** Hour and minutes on the 24-hour clock, as `HH:MM`. */
export function TimePick({ value, onChange, label, step = 5 }: { value: string; onChange: (v: string) => void; label: string; step?: number }) {
  const [h = "", m = ""] = value.split(":");
  const minutes = Array.from({ length: Math.ceil(60 / step) }, (_, i) => two(i * step));
  if (m && !minutes.includes(m)) minutes.push(m);
  minutes.sort();
  return (
    <span className="flex items-center gap-1.5">
      <Select aria-label={`${label}: ώρα`} className="w-[4.5rem] tabular-nums" value={h} onChange={(e) => onChange(`${e.target.value}:${m || "00"}`)}>
        {!h && <option value="">--</option>}
        {Array.from({ length: 24 }, (_, i) => <option key={i} value={two(i)}>{two(i)}</option>)}
      </Select>
      <span aria-hidden className="text-ink-300">:</span>
      <Select aria-label={`${label}: λεπτά`} className="w-[4.5rem] tabular-nums" value={m} disabled={!h} onChange={(e) => onChange(`${h}:${e.target.value}`)}>
        {!m && <option value="">--</option>}
        {minutes.map((x) => <option key={x} value={x}>{x}</option>)}
      </Select>
    </span>
  );
}

const DAY = new Intl.DateTimeFormat("el-GR", { weekday: "long", day: "numeric", month: "long", timeZone: "UTC" });

/** «Σήμερα στις 12:20, το μεσημέρι» of an Athens wall time `YYYY-MM-DDTHH:MM`. */
export function inWords(at: string, now = new Date()): string | null {
  const [day, time] = at.split("T");
  if (!/^\d{4}-\d\d-\d\d$/.test(day ?? "") || !/^\d\d:\d\d$/.test(time ?? "")) return null;
  const today = athensLocal(now).slice(0, 10);
  const away = Math.round((Date.parse(day) - Date.parse(today)) / 86_400_000);
  const name = away === 0 ? "Σήμερα" : away === 1 ? "Αύριο" : away === -1 ? "Χθες" : DAY.format(new Date(`${day}T00:00Z`));
  return `${name} στις ${time}, ${partOfDay(Number(time.slice(0, 2)))}`;
}

/** Day and time in Athens as `YYYY-MM-DDTHH:MM`, with what was chosen said in words under it. */
export function DateTimePick({ value, onChange, label, step, className }: { value: string; onChange: (v: string) => void; label: string; step?: number; className?: string }) {
  const [day = "", time = ""] = value.split("T");
  return (
    <div role="group" aria-label={label} className={cx("min-w-0", className)}>
      <span aria-hidden className="mb-1 block text-xs font-medium text-ink-300">{label}</span>
      <div className="flex flex-wrap items-center gap-2">
        <Input type="date" aria-label={`${label}: ημέρα`} className="w-auto min-w-0" value={day} onChange={(e) => onChange(`${e.target.value}T${time}`)} />
        <TimePick label={label} step={step} value={time} onChange={(t) => onChange(`${day}T${t}`)} />
      </div>
      <span className="mt-1 block text-xs text-ink-400">{inWords(value) ?? "Διάλεξε μέρα και ώρα."}</span>
    </div>
  );
}
