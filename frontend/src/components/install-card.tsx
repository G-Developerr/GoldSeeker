"use client";

import { useSyncExternalStore } from "react";
import { Alert, Button, Card } from "@/components/ui";
import { canInstall, deviceKind, install, isInstalled, onInstallChange } from "@/lib/device";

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
        <ol className="list-decimal space-y-1.5 pl-5 text-sm text-ink-200">
          <li>Πάτα το κουμπί <b>Κοινή χρήση</b> του Safari (τετράγωνο με βέλος προς τα πάνω).</li>
          <li>Διάλεξε <b>Προσθήκη στην οθόνη Αφετηρίας</b>.</li>
          <li>Πάτα <b>Προσθήκη</b> και άνοιξε το εικονίδιο. Την πρώτη φορά συνδέεσαι ξανά.</li>
        </ol>
      ) : (
        <p className="text-sm text-ink-200">
          Άνοιξε το μενού του browser (συνήθως ⋮) και διάλεξε <b>Εγκατάσταση εφαρμογής</b> ή <b>Προσθήκη στην αρχική οθόνη</b>.
        </p>
      )}
    </Card>
  );
}
