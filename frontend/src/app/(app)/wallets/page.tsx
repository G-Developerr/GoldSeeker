"use client";

import Link from "next/link";
import { useState } from "react";
import { LoadFailed, Stale } from "@/components/data-state";
import { Alert, Badge, Button, Card, Field, Input, PageHeader, Spinner, Stat } from "@/components/ui";
import { del, post } from "@/lib/api";
import { athens, count, money, price, quantity } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import type { WalletsView, WatchedWallet } from "@/lib/types";

function WalletCard({ w, onChange }: { w: WatchedWallet; onChange: (v: WalletsView) => void }) {
  const act = useAction();
  const [open, setOpen] = useState(false);
  async function run(call: () => Promise<WalletsView>) {
    const r = await act.run(call);
    if (r) onChange(r);
  }
  return (
    <Card
      title={w.label}
      subtitle={<>{w.network_name} · <button type="button" className="break-all text-left tabular-nums hover:text-gold-300" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? w.address : w.short}</button></>}
      actions={
        <div className="flex gap-2">
          <Button variant="ghost" disabled={act.busy} onClick={() => run(() => post(`/api/wallets/${w.id}/check`))}>{act.busy ? "Έλεγχος…" : "Έλεγχος τώρα"}</Button>
          <Button variant="danger" disabled={act.busy} aria-label={`Σβήσιμο: ${w.label}`} onClick={() => { if (window.confirm(`Να σταματήσει η παρακολούθηση για «${w.label}»; Στο ίδιο το πορτοφόλι δεν αλλάζει τίποτα.`)) void run(() => del(`/api/wallets/${w.id}`)); }}>Σβήσιμο</Button>
        </div>
      }
    >
      {act.error && <div className="mb-3"><Alert tone="critical">{act.error}</Alert></div>}
      {w.failed && <div className="mb-3"><Alert tone="warning">Η υπηρεσία {w.service} δεν απάντησε.{w.checked_at ? " Βλέπεις τα προηγούμενα υπόλοιπα." : " Δοκίμασε σε λίγο."}</Alert></div>}
      {w.coins.length > 0 ? (
        <ul className="divide-y divide-ink-800">
          {w.coins.map((c) => (
            <li key={c.coingecko_id} className="flex items-baseline justify-between gap-3 py-2 text-sm first:pt-0">
              <span className="min-w-0">
                {c.has_page ? <Link href={`/asset?id=${c.coingecko_id}`} className="font-medium hover:text-gold-300">{c.symbol}</Link> : <span className="font-medium">{c.symbol}</span>}
                <span className="ml-2 tabular-nums text-ink-300">{quantity(c.quantity)}</span>
              </span>
              <span className="shrink-0 text-right tabular-nums">
                {c.value_eur ? money(c.value_eur) : <span className="text-ink-400">χωρίς τιμή</span>}
                {c.price_eur != null && <span className="block text-xs text-ink-400">{price(c.price_eur)}</span>}
              </span>
            </li>
          ))}
        </ul>
      ) : w.checked_at && <p className="text-sm text-ink-400">Δεν έχει υπόλοιπο που αναγνωρίζεται.</p>}
      {w.unlisted ? (
        <p className="mt-3 text-xs text-warn">Έχει κι άλλα tokens, αλλά δεν κατέβηκε ακόμη ο κατάλογος που δείχνει ποια είναι γνήσια. Ξαναδοκίμασε σε λίγο.</p>
      ) : w.unknown_tokens > 0 && (
        <p className="mt-3 text-xs text-ink-400">Και {count(w.unknown_tokens, "άγνωστο token που δεν μετρήθηκε", "άγνωστα tokens που δεν μετρήθηκαν")}. Οποιοσδήποτε μπορεί να στείλει ψεύτικο token σε μια διεύθυνση: μην πατάς τα links που γράφουν.</p>
      )}
      <p className="mt-3 text-xs text-ink-400">
        {w.checked_at ? `Έλεγχος ${athens(w.checked_at)}` : "Δεν έχει ελεγχθεί ακόμη"}
        {w.changed_at && ` · Τελευταία αλλαγή που είδε η εφαρμογή ${athens(w.changed_at)}`}
      </p>
    </Card>
  );
}

export default function WalletsPage() {
  const page = useApi<WalletsView>("/api/wallets");
  const { data, loading, setData } = page;
  const act = useAction();
  const [address, setAddress] = useState("");
  const [label, setLabel] = useState("");
  const [agreed, setAgreed] = useState(false);
  if (loading && !data) return <div className="flex justify-center py-20"><Spinner /></div>;
  if (!data) return <LoadFailed of={page} />;

  async function add(e: React.FormEvent) {
    e.preventDefault();
    const r = await act.run(() => post<WalletsView>("/api/wallets", { address, label, agreed }));
    setAddress(""); // also after a refusal: it may have been a key
    if (r) {
      setLabel("");
      setAgreed(false);
      setData(r);
    }
  }

  return (
    <>
      <Stale of={page} />
      <PageHeader title="Πορτοφόλια" subtitle="Βλέπεις τι έχει μια διεύθυνση Bitcoin, Ethereum ή Solana, και μαθαίνεις αν κουνηθεί κάτι. Η εφαρμογή μόνο διαβάζει: δεν μπορεί να στείλει τίποτα." />
      <div className="space-y-6">
        {data.wallets.length > 0 && data.total_eur && (
          <div className="grid gap-4 sm:grid-cols-2">
            <Stat label="Σύνολο" value={money(data.total_eur)} tone="gold" hint={data.partial ? "χωρίς όσα δεν έχουν τιμή" : `${count(data.wallets.length, "πορτοφόλι", "πορτοφόλια")}, με τις τιμές της τελευταίας σάρωσης`} />
          </div>
        )}
        {data.more_than_written.length > 0 && (
          <Alert tone="info">
            {`Στις διευθύνσεις υπάρχουν περισσότερα από όσα έχεις γράψει στο χαρτοφυλάκιο: ${data.more_than_written.map((m) => `${m.symbol} (${quantity(m.in_wallets)} εδώ, ${quantity(m.in_portfolio)} στο χαρτοφυλάκιο)`).join(", ")}. Αν τα αγόρασες, γράψε την αγορά με την τιμή της. Μια μεταφορά δεν είναι αγορά, γι᾽ αυτό δεν προστέθηκε τίποτα μόνο του.`}
          </Alert>
        )}
        {data.wallets.length > 0 && (
          <div className="grid items-start gap-4 lg:grid-cols-2">
            {data.wallets.map((w) => <WalletCard key={w.id} w={w} onChange={setData} />)}
          </div>
        )}
        {data.wallets.length < data.max && (
          <Card title="Νέα διεύθυνση" subtitle="Μόνο η δημόσια διεύθυνση, αυτή που δίνεις για να σου στείλουν νομίσματα.">
            <Alert tone="warning">Ποτέ ιδιωτικό κλειδί ή τις 12 ή 24 λέξεις ανάκτησης, ούτε εδώ ούτε πουθενά αλλού. Αν γραφτούν κατά λάθος, η εφαρμογή τα αρνείται και δεν τα κρατάει.</Alert>
            <form onSubmit={add} className="mt-4 space-y-4">
              <div className="grid gap-4 sm:grid-cols-3">
                <div className="sm:col-span-2">
                  <Field label="Δημόσια διεύθυνση"><Input value={address} onChange={(e) => setAddress(e.target.value)} autoComplete="off" spellCheck={false} autoCapitalize="none" placeholder="0x…, bc1… ή διεύθυνση Solana" required /></Field>
                </div>
                <Field label="Όνομα (προαιρετικό)"><Input value={label} onChange={(e) => setLabel(e.target.value)} maxLength={60} placeholder="π.χ. Ledger" /></Field>
              </div>
              <label className="flex items-start gap-3 text-sm text-ink-300">
                <input type="checkbox" className="mt-1" checked={agreed} onChange={(e) => setAgreed(e.target.checked)} />
                <span>Δέχομαι να στέλνεται η διεύθυνση στη δημόσια υπηρεσία του δικτύου της (mempool.space, ethplorer.io ή solana.com) για να διαβαστεί το υπόλοιπο. Δεν στέλνεται τίποτα άλλο για μένα, αλλά η υπηρεσία μπορεί να δει ότι κάποιος από τη σύνδεσή μου ενδιαφέρεται για αυτήν.</span>
              </label>
              {act.error && <Alert tone="critical">{act.error}</Alert>}
              <Button type="submit" disabled={act.busy || !address.trim() || !agreed}>{act.busy ? "Διαβάζεται…" : "Παρακολούθηση"}</Button>
            </form>
          </Card>
        )}
        <p className="text-xs text-ink-400">
          <Badge>Κρυπτογραφημένα</Badge> Οι διευθύνσεις και τα υπόλοιπα μένουν κρυπτογραφημένα στη συσκευή σου και δεν πηγαίνουν ποτέ σε AI. Ελέγχονται κάθε 6 ώρες.
        </p>
      </div>
    </>
  );
}
