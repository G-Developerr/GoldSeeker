import { number } from "@/lib/format";
import { twoReadings } from "@/lib/numbers";

/** Under a box where "1.234" was typed: which of the two numbers is it? */
export function NumberChoice({ value, onPick }: { value: string; onPick: (v: string) => void }) {
  const two = twoReadings(value);
  if (!two) return null;
  return (
    <div className="mt-1.5 flex flex-wrap items-center gap-2 text-xs text-warn" role="alert">
      Ποιο εννοείς;
      {two.map((v, i) => (
        <button key={v} type="button" onClick={() => onPick(v)} className="rounded border border-warn/50 px-2 py-0.5 tabular-nums hover:bg-warn/10">
          {i === 0 ? v : `${number(v)} (χιλιάδες)`}
        </button>
      ))}
    </div>
  );
}
