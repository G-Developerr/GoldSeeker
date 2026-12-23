// Notifications of this device, on its lock screen. Nothing here runs before the owner presses the button.
import { ApiError, post } from "./api";

export interface PushState {
  key: string;
  devices: { id: string; user_agent: string | null; added_at: string; this: boolean }[];
}

/** "install": an iPhone or iPad gives notifications only to an app on its Home Screen. */
export type PushSupport = "yes" | "install" | "denied" | "no";

export function pushSupport(installed: boolean, apple: boolean): PushSupport {
  if (apple && !installed) return "install";
  if (window.location.protocol !== "https:" || !("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) return "no";
  return Notification.permission === "denied" ? "denied" : "yes";
}

const bytes = (b64: string) => Uint8Array.from(atob(b64.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));

async function subscription() {
  if (!("serviceWorker" in navigator)) return null;
  const app = await navigator.serviceWorker.getRegistration();
  return (await app?.pushManager?.getSubscription()) ?? null;
}

const tell = (s: PushSubscription, renew = false) => {
  const { endpoint, keys } = s.toJSON();
  return post<PushState>("/api/push/devices", { endpoint, p256dh: keys?.p256dh, auth: keys?.auth, renew });
};

/** Call it straight from the press: iOS shows its question only then. */
export async function turnOn(key: string): Promise<PushState> {
  const answer = await Notification.requestPermission();
  if (answer !== "granted") throw new Error("Η συσκευή δεν έδωσε άδεια για ειδοποιήσεις. Άλλαξέ το από τις ρυθμίσεις της, στο GoldSeeker.");
  const app = await navigator.serviceWorker.ready;
  const old = await app.pushManager.getSubscription();
  // Made for another installation of GoldSeeker: it cannot be used from this one.
  const same = old && old.options.applicationServerKey && btoa(String.fromCharCode(...new Uint8Array(old.options.applicationServerKey))) === btoa(String.fromCharCode(...bytes(key)));
  if (old && !same) await old.unsubscribe();
  try {
    return await tell((same && old) || (await app.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: bytes(key) })));
  } catch (e) {
    if (e instanceof DOMException) throw new Error("Η συσκευή δεν μπόρεσε να ανοίξει τις ειδοποιήσεις. Έλεγξε τη σύνδεση στο ίντερνετ και δοκίμασε ξανά.");
    throw e;
  }
}

export async function turnOff() {
  await (await subscription())?.unsubscribe();
}

/** After a new sign-in the computer has to know that the notifications of this device belong to it. */
export async function renew() {
  if (!("Notification" in window) || Notification.permission !== "granted") return;
  const s = await subscription();
  if (!s) return;
  try {
    await tell(s, true);
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) await s.unsubscribe(); // removed from another device
    else throw e;
  }
}

/** The number on the icon of the app. */
export function badge(unread: number) {
  const n = navigator as { setAppBadge?: (n: number) => Promise<void>; clearAppBadge?: () => Promise<void> };
  void (unread > 0 ? n.setAppBadge?.(unread) : n.clearAppBadge?.())?.catch(() => undefined);
}
