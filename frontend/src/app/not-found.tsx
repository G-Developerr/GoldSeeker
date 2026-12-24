import type { Metadata } from "next";
import Link from "next/link";
import { AgentAvatar } from "@/components/agent";

export const metadata: Metadata = { title: "Δεν υπάρχει αυτή η σελίδα · GoldSeeker" };

const PLACES = [
  ["/", "Ημερήσια Σύνοψη"],
  ["/portfolio", "Χαρτοφυλάκιο"],
  ["/market", "Αγορά"],
  ["/agent", "Ρώτησε τον βοηθό"],
] as const;

/** An address that leads nowhere: an old bookmark, or a page that has been renamed. */
export default function NotFound() {
  return (
    <main className="grid min-h-dvh place-items-center px-5 py-10">
      <div className="w-full max-w-md text-center">
        <div className="enter flex justify-center"><AgentAvatar size={88} /></div>
        <h1 className="enter mt-7 text-2xl font-semibold text-ink-100">Κοίταξα παντού, δεν υπάρχει αυτή η σελίδα</h1>
        <p className="enter mt-2 text-sm text-ink-300">Η διεύθυνση άλλαξε ή γράφτηκε λάθος. Τα δεδομένα σου δεν έπαθαν τίποτα.</p>
        <nav aria-label="Πού να πας" className="enter mt-7 grid grid-cols-2 gap-2 text-sm">
          {PLACES.map(([href, label], i) => (
            <Link key={href} href={href} className={i === 0 ? "rounded-lg bg-gold-500 px-3 py-2.5 font-medium text-ink-950 hover:bg-gold-400" : "rounded-lg border border-ink-600 px-3 py-2.5 text-ink-100 hover:border-gold-500"}>{label}</Link>
          ))}
        </nav>
      </div>
    </main>
  );
}
