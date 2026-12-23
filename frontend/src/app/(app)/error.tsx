"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { Button, Card } from "@/components/ui";
import { post } from "@/lib/api";

/** A page that could not be drawn. The menu stays, and the request for the fix is written by itself. */
export default function PageError({ error, retry }: { error: unknown; retry: () => void }) {
  const page = usePathname();
  const [noted, setNoted] = useState(false);

  useEffect(() => {
    console.error(error);
    // A file of the previous version, asked for after an update: loading again is the whole fix.
    if (!(error instanceof Error) || error.name === "ChunkLoadError") return;
    let here = true;
    post<{ id: number | null }>("/api/improvements/page-error", { page, name: error.name, message: error.message.slice(0, 300) })
      .then((r) => here && setNoted(r.id !== null))
      .catch(() => undefined); // no connection: the page says how to try again anyway
    return () => {
      here = false;
    };
  }, [error, page]);

  return (
    <Card title="Αυτή η σελίδα δεν άνοιξε" subtitle="Τα δεδομένα σου δεν έπαθαν τίποτα.">
      <p className="text-sm text-ink-300">
        Δοκίμασε ξανά. Αν δεν φτιάξει, κλείσε εντελώς την εφαρμογή και άνοιξέ την πάλι.
        {noted && (
          <>
            {" "}Έγραψα τι πρέπει να διορθωθεί στα{" "}
            <Link href="/improvements" className="text-gold-300 underline">Αιτήματα βελτίωσης</Link>, για να το στείλεις.
          </>
        )}
      </p>
      <div className="mt-4 flex flex-wrap gap-2">
        <Button onClick={() => retry()}>Δοκίμασε ξανά</Button>
        <Button variant="ghost" onClick={() => window.location.reload()}>Φόρτωση από την αρχή</Button>
      </div>
    </Card>
  );
}
