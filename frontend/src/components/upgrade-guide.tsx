"use client";

import Link from "next/link";
import { useState, type ReactNode } from "react";
import { Card, Select } from "@/components/ui";
import { useApi } from "@/lib/hooks";
import type { DesktopState } from "@/lib/types";

type System = DesktopState["system"];

const INSTALL: Record<System, ReactNode[]> = {
  windows: [
    <>Κατέβασε το νέο <b>GoldSeeker-Setup</b> και άνοιξέ το με διπλό κλικ. Αν βγει μπλε παράθυρο των Windows, πάτα «Περισσότερες πληροφορίες» και μετά «Εκτέλεση οπωσδήποτε».</>,
    <>Πάτα Next και Install. Κλείνει μόνο του το παλιό και βάζει το νέο στη θέση του. Μην κάνεις πρώτα απεγκατάσταση, δεν χρειάζεται.</>,
  ],
  mac: [
    <>Κλείσε το GoldSeeker εντελώς, από το κουμπί πιο πάνω σε αυτή τη σελίδα.</>,
    <>Κατέβασε το νέο αρχείο, αποσυμπίεσέ το και σύρε το GoldSeeker στον φάκελο Εφαρμογές. Διάλεξε «Αντικατάσταση».</>,
    <>Την πρώτη φορά: δεξί κλικ, Άνοιγμα. Αν δεν σε αφήνει, Ρυθμίσεις συστήματος, Απόρρητο και ασφάλεια, «Άνοιγμα ούτως ή άλλως».</>,
  ],
  linux: [
    <>Κλείσε το GoldSeeker εντελώς, από το κουμπί πιο πάνω σε αυτή τη σελίδα.</>,
    <>Κατέβασε το νέο <code>.tar.gz</code>, σβήσε τον παλιό φάκελο του προγράμματος και αποσυμπίεσε το νέο στην ίδια θέση. Τα δεδομένα σου είναι αλλού, στο <code>~/.local/share/goldseeker</code>.</>,
    <>Άνοιξέ το με <code>./GoldSeeker/GoldSeeker</code>.</>,
  ],
};

/** How to put a newer version over this one. Nothing here checks for updates or downloads anything. */
export function UpgradeGuide({ version }: { version: string }) {
  const desktop = useApi<DesktopState>("/api/desktop").data;
  const [picked, setPicked] = useState<System | null>(null);
  const system = picked ?? desktop?.system ?? "windows";
  const steps: ReactNode[] = [
    <>
      Κάνε <Link href="/security#backups" className="text-gold-300 underline">Backup τώρα</Link> και βεβαιώσου ότι έχεις φυλάξει το κλειδί ανάκτησης, στην ίδια σελίδα. Είναι για κάθε ενδεχόμενο.
    </>,
    ...INSTALL[system],
    <>Άνοιξε το GoldSeeker και έλα σε αυτή τη σελίδα. Στην κορυφή της πρέπει να γράφει τη νέα έκδοση (τώρα είναι η {version}).</>,
  ];
  return (
    <div id="upgrade" className="mb-6 scroll-mt-24">
      <Card
        title="Οδηγός αναβάθμισης"
        subtitle="Πώς βάζεις νεότερη έκδοση χωρίς να χάσεις τίποτα. Ο λογαριασμός, οι κινήσεις και οι ρυθμίσεις σου μένουν."
        actions={
          <Select className="w-32" value={system} onChange={(e) => setPicked(e.target.value as System)} aria-label="Σύστημα υπολογιστή">
            <option value="windows">Windows</option>
            <option value="mac">Mac</option>
            <option value="linux">Linux</option>
          </Select>
        }
      >
        <ol className="list-decimal space-y-2 pl-5 text-sm text-ink-200 marker:text-gold-400">
          {steps.map((s, i) => (
            <li key={i}>{s}</li>
          ))}
        </ol>
        <p className="mt-4 text-sm text-ink-300">
          Αν η νέα έκδοση χρειάζεται αλλαγή στη βάση, η εφαρμογή κρατάει πρώτα αντίγραφο. Αν κάτι δεν πετύχει, το ξαναβάζει μόνη της και σου το λέει.
        </p>
        <details className="mt-3 text-sm text-ink-300">
          <summary className="cursor-pointer text-gold-300">Αν κάτι πάει στραβά</summary>
          <ul className="mt-2 list-disc space-y-1.5 pl-5">
            <li>Λέει ότι τα δεδομένα είναι από νεότερη έκδοση: άνοιξες παλιότερο πρόγραμμα. Εγκατέστησε ξανά το πιο νέο.</li>
            <li>Λέει ότι η αναβάθμιση δεν πέτυχε: τα δεδομένα σου είναι όπως ήταν. Βάλε ξανά την προηγούμενη έκδοση και συνέχισε κανονικά.</li>
            <li>Γράφει ακόμα την παλιά έκδοση: κλείσε το εντελώς από εδώ και ξανάνοιξέ το.</li>
            <li>Θέλεις να γυρίσεις σε ένα παλιότερο backup: Ασφάλεια, Κρυπτογραφημένα backups, Επαναφορά.</li>
          </ul>
        </details>
        <p className="mt-3 text-xs text-ink-400">
          Η εφαρμογή δεν ψάχνει και δεν κατεβάζει μόνη της νέες εκδόσεις. Στο κινητό και στο τάμπλετ δεν κάνεις τίποτα: παίρνουν τη νέα έκδοση από τον υπολογιστή.
          {desktop && !desktop.supported && " Αν το τρέχεις σε server με Docker, τα βήματα είναι στο αρχείο docs/DEPLOYMENT.md."}
        </p>
      </Card>
    </div>
  );
}
