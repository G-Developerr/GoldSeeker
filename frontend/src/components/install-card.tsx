"use client";

import { useSyncExternalStore } from "react";
import { Alert, Button, Card } from "@/components/ui";
import { canInstall, deviceKind, install, isInstalled, onInstallChange } from "@/lib/device";
import { PHONE } from "@/lib/where";

const never = () => () => undefined;

export const useInstalled = () => useSyncExternalStore(never, isInstalled, () => true);
export const useDeviceKind = () => useSyncExternalStore(never, deviceKind, () => "computer" as const);
const useCanInstall = () => useSyncExternalStore(onInstallChange, canInstall, () => false);

/** How GoldSeeker becomes an app with its own icon on the device that shows this page. */
export function InstallCard() {
  const installed = useInstalled();
  const ready = useCanInstall();
  const kind = useDeviceKind();
  if (installed)
    return (
      <Card title="Σε αυτή τη συσκευή">
        <Alert tone="success">Το GoldSeeker είναι εγκατεστημένο εδώ σαν κανονική εφαρμογή.</Alert>
      </Card>
    );
  const apple = kind === "iphone" || kind === "ipad";
  return (
    <Card title="Βάλε το εικονίδιο στην αρχική οθόνη" subtitle="Μετά ανοίγει σαν κανονική εφαρμογή, σε όλη την οθόνη.">
      {ready ? (
        <Button onClick={() => void install()}>Εγκατάσταση</Button>
      ) : apple ? (
        <>
          <ol className="list-decimal space-y-1.5 pl-5 text-sm text-ink-200">
            <li>Στο Safari πάτα <b>Κοινή χρήση</b> (τετράγωνο με βέλος προς τα πάνω). Αν δεν το βλέπεις, πάτα πρώτα το κουμπί του μενού δίπλα στη διεύθυνση.</li>
            <li>Κατέβα στη λίστα και διάλεξε <b>Προσθήκη στην οθόνη Αφετηρίας</b>. Αν λείπει, είναι στο τέλος, στην «Επεξεργασία ενεργειών».</li>
            <li>Άφησε ανοιχτό το «Άνοιγμα ως εφαρμογή ιστού», πάτα <b>Προσθήκη</b> και άνοιξε το εικονίδιο.{!PHONE && " Την πρώτη φορά συνδέεσαι ξανά."}</li>
          </ol>
          <p className="mt-3 text-xs text-ink-400">Άνοιξε μέσα σε άλλη εφαρμογή, π.χ. από ένα μήνυμα; Πάτα πρώτα την <b>πυξίδα</b>, για να πας στο Safari.</p>
        </>
      ) : (
        <p className="text-sm text-ink-200">
          Άνοιξε το μενού του browser (συνήθως ⋮) και διάλεξε <b>Εγκατάσταση εφαρμογής</b> ή <b>Προσθήκη στην αρχική οθόνη</b>.
        </p>
      )}
    </Card>
  );
}
