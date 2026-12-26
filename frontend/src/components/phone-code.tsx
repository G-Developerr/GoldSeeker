"use client";

import { useEffect, useRef, useState } from "react";
import { Alert, Button } from "@/components/ui";

type Reader = typeof import("jsqr").default;
const reader = async (): Promise<Reader> => (await import("jsqr")).default;

const PHOTO = [1600, 800]; // the larger finds a small code, the smaller forgives a blurred one
const CAMERA = [1600, 500]; // in a dark room the picture has grain, and smaller has less of it

/** What is written in the part x, y, w, h of a picture, with its long side at most `side`. */
function read(jsqr: Reader, from: CanvasImageSource, [x, y, w, h]: [number, number, number, number], side: number, canvas: HTMLCanvasElement): string | null {
  const k = Math.min(1, side / Math.max(w, h));
  canvas.width = Math.round(w * k);
  canvas.height = Math.round(h * k);
  const c = canvas.getContext("2d", { willReadFrequently: true });
  if (!c) return null;
  c.drawImage(from, x, y, w, h, 0, 0, canvas.width, canvas.height);
  const d = c.getImageData(0, 0, canvas.width, canvas.height);
  return jsqr(d.data, d.width, d.height, { inversionAttempts: "dontInvert" })?.data || null;
}

const NO_CAMERA = "Η κάμερα δεν άνοιξε. Δώσε άδεια στο GoldSeeker ή βγάλε μια φωτογραφία τον κωδικό με το κουμπί πιο κάτω.";

/** The code on the computer's screen, with the camera or from a photo of it. The picture stays on the phone. */
export function ScanCode({ onCode, busy }: { onCode: (text: string) => void; busy: boolean }) {
  const video = useRef<HTMLVideoElement>(null);
  const [live, setLive] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!live) return;
    let on = true;
    let stream: MediaStream | null = null;
    let timer = 0;
    const canvas = document.createElement("canvas");
    (async () => {
      const jsqr = await reader();
      if (!on) return;
      const s = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment", width: { ideal: 1280 } }, audio: false });
      stream = s;
      const v = video.current;
      if (!on || !v) return s.getTracks().forEach((t) => t.stop());
      v.srcObject = s;
      await v.play();
      let n = 0;
      const look = () => {
        if (!on) return;
        const [w, h] = [v.videoWidth, v.videoHeight];
        const s = Math.min(w, h); // the square that the screen shows
        let text: string | null = null;
        try {
          if (s) text = read(jsqr, v, [(w - s) / 2, (h - s) / 2, s, s], CAMERA[n++ % 2], canvas);
        } catch {} // a phone that is short of memory loses a picture now and then: the next one comes at once
        if (text) {
          setLive(false);
          onCode(text);
        } else timer = window.setTimeout(look, 150);
      };
      look();
    })().catch(() => {
      if (!on) return;
      setLive(false);
      setError(NO_CAMERA);
    });
    return () => {
      on = false;
      window.clearTimeout(timer);
      stream?.getTracks().forEach((t) => t.stop());
    };
  }, [live, onCode]);

  async function photo(file: File | undefined) {
    if (!file) return;
    setError(null);
    const url = URL.createObjectURL(file);
    try {
      const img = new Image();
      img.src = url;
      await img.decode();
      const [jsqr, canvas] = [await reader(), document.createElement("canvas")];
      const text = PHOTO.reduce<string | null>((found, side) => found ?? read(jsqr, img, [0, 0, img.naturalWidth, img.naturalHeight], side, canvas), null);
      if (text) onCode(text);
      else setError("Δεν βρήκα τον κωδικό στη φωτογραφία. Βγάλ' τη πιο κοντά, με όλο το τετράγωνο μέσα.");
    } catch {
      setError("Η φωτογραφία δεν άνοιξε. Δοκίμασε άλλη.");
    } finally {
      URL.revokeObjectURL(url);
    }
  }

  return (
    <div className="space-y-3">
      {live ? (
        <>
          <video ref={video} playsInline muted className="aspect-square w-full animate-fade rounded-xl border border-gold-500/60 bg-black object-cover" aria-label="Κάμερα" />
          <p className="text-center text-sm text-ink-300">Βάλε μέσα όλο το τετράγωνο από την οθόνη του υπολογιστή.</p>
          <Button variant="ghost" className="w-full" onClick={() => setLive(false)}>Άκυρο</Button>
        </>
      ) : (
        <>
          <Button className="w-full" disabled={busy} onClick={() => { setError(null); setLive(true); }}>{busy ? "Συνδέεται…" : "Σκάναρε τον κωδικό"}</Button>
          <label className="block cursor-pointer py-2 text-center text-sm text-gold-300">
            Ή από φωτογραφία
            <input type="file" accept="image/*" className="sr-only" disabled={busy} onChange={(e) => { void photo(e.target.files?.[0]); e.target.value = ""; }} />
          </label>
        </>
      )}
      {error && <Alert tone="warning">{error}</Alert>}
    </div>
  );
}
