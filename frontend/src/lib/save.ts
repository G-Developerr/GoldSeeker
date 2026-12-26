import { deviceKind, isInstalled } from "./device";
import { ask } from "./phone";
import { PHONE } from "./where";

/** On an iPhone or iPad the installed app has no downloads: a file covers the screen with no way back.
 * There it goes through the system's own menu (Αρχεία, AirDrop, email). */
export const savesByMenu = () => isInstalled() && ["iphone", "ipad"].includes(deviceKind()) && typeof navigator.canShare === "function";

/** False when iOS wants one more press, because the file took long to come. */
export async function saveByMenu(file: File): Promise<boolean> {
  try {
    await navigator.share({ files: [file] });
    return true;
  } catch (e) {
    if (e instanceof DOMException && e.name === "AbortError") return true; // the menu was closed
    if (e instanceof DOMException && e.name === "NotAllowedError") return false;
    throw e;
  }
}

/** `told`: what the app answered, when it says why there is no file. */
export class NoFile extends Error {
  constructor(status: number, public told: string | null) {
    super(told ?? `Δεν κατέβηκε (σφάλμα ${status}).`);
  }
}

export async function fetchFile(href: string): Promise<File> {
  const r = PHONE ? await ask(href) : await fetch(href, { credentials: "same-origin", cache: "no-store" });
  if (!r.ok) {
    const d = (await r.json().catch(() => null)) as { detail?: unknown } | null;
    throw new NoFile(r.status, typeof d?.detail === "string" ? d.detail : null);
  }
  const name = /filename="?([^";]+)"?/.exec(r.headers.get("content-disposition") ?? "")?.[1] ?? "goldseeker";
  return new File([await r.blob()], name, { type: r.headers.get("content-type")?.split(";")[0] || "application/octet-stream" });
}

/** On the phone's own GoldSeeker there is no address to download from: the file is already here. */
export function download(file: File): true {
  const url = URL.createObjectURL(file);
  const a = Object.assign(document.createElement("a"), { href: url, download: file.name });
  a.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
  return true;
}
