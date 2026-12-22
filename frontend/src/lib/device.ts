// The device the app is opened on: is it installed, and how is it installed here.

interface InstallEvent extends Event {
  prompt(): Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed" }>;
}

let waiting: InstallEvent | null = null;
const listeners = new Set<() => void>();
const changed = () => listeners.forEach((l) => l());

/** Chrome, Edge and Android offer installation once, early: keep the offer until the owner asks. */
export function listenForInstall() {
  const offer = (e: Event) => {
    e.preventDefault();
    waiting = e as InstallEvent;
    changed();
  };
  const done = () => {
    waiting = null;
    changed();
  };
  window.addEventListener("beforeinstallprompt", offer);
  window.addEventListener("appinstalled", done);
  return () => {
    window.removeEventListener("beforeinstallprompt", offer);
    window.removeEventListener("appinstalled", done);
  };
}

export function onInstallChange(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export const canInstall = () => waiting !== null;

export async function install() {
  const offer = waiting;
  if (!offer) return;
  waiting = null;
  await offer.prompt();
  await offer.userChoice.catch(() => undefined);
  changed();
}

export function isInstalled() {
  return window.matchMedia("(display-mode: standalone)").matches || (navigator as { standalone?: boolean }).standalone === true;
}

export type DeviceKind = "iphone" | "ipad" | "android" | "computer";

export function deviceKind(): DeviceKind {
  const ua = navigator.userAgent;
  if (/iPhone|iPod/.test(ua)) return "iphone";
  // An iPad introduces itself as a Mac, but a Mac has no touch screen.
  if (/iPad/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1)) return "ipad";
  if (/Android/.test(ua)) return "android";
  return "computer";
}

/** A session's user agent in words. Only what the browser says about itself, so it can be wrong. */
export function deviceName(ua: string | null): string {
  if (!ua) return "Άγνωστη συσκευή";
  const system = /iPhone|iPod/.test(ua)
    ? "iPhone"
    : /iPad/.test(ua)
      ? "iPad"
      : /Android/.test(ua)
        ? /Mobile/.test(ua)
          ? "Κινητό Android"
          : "Τάμπλετ Android"
        : /Windows/.test(ua)
          ? "Windows"
          : /Macintosh/.test(ua)
            ? "Mac ή iPad"
            : /Linux/.test(ua)
              ? "Linux"
              : null;
  const browser = /Edg(A|iOS)?\//.test(ua)
    ? "Edge"
    : /SamsungBrowser/.test(ua)
      ? "Samsung Internet"
      : /Firefox|FxiOS/.test(ua)
        ? "Firefox"
        : /Chrome|CriOS/.test(ua)
          ? "Chrome"
          : /Safari|AppleWebKit/.test(ua)
            ? "Safari"
            : null;
  return [system, browser].filter(Boolean).join(" · ") || "Άγνωστη συσκευή";
}

/** Gliding scroll, or a plain jump for whoever turned animations off on the device. */
export const scrollStyle = (): ScrollBehavior => (window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth");
