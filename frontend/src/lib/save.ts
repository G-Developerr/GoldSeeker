import { deviceKind, isInstalled } from "./device";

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

export async function fetchFile(href: string): Promise<File> {
  const r = await fetch(href, { credentials: "same-origin", cache: "no-store" });
  if (!r.ok) throw new Error(`Δεν κατέβηκε (σφάλμα ${r.status}).`);
  const name = /filename="?([^";]+)"?/.exec(r.headers.get("content-disposition") ?? "")?.[1] ?? "goldseeker";
  return new File([await r.blob()], name, { type: r.headers.get("content-type")?.split(";")[0] || "application/octet-stream" });
}
