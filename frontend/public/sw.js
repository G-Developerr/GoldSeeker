// GoldSeeker on a phone or tablet. Kept on the device: the program's own files (scripts, styles, icons)
// and one page that explains why the computer does not answer. Never kept: pages, answers of the
// server, amounts, or anything else about the owner.
const CACHE = "goldseeker-files-1";
const OFFLINE = "/offline.html";
const BUILD_FILES = "/_next/static/"; // a new version has new names
const MAX_FILES = 300;

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE)
      .then((c) => c.addAll([OFFLINE, "/icons/icon-192.png"]))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((names) => Promise.all(names.filter((n) => n !== CACHE).map((n) => caches.delete(n))))
      .then(() => self.clients.claim()),
  );
});

async function buildFile(request) {
  const cache = await caches.open(CACHE);
  const kept = await cache.match(request);
  if (kept) return kept;
  const answer = await fetch(request);
  if (answer.ok) {
    await cache.put(request, answer.clone());
    const files = (await cache.keys()).filter((r) => new URL(r.url).pathname.startsWith(BUILD_FILES));
    await Promise.all(files.slice(0, Math.max(0, files.length - MAX_FILES)).map((r) => cache.delete(r)));
  }
  return answer;
}

async function icon(request) {
  try {
    return await fetch(request);
  } catch {
    return (await caches.match(request)) ?? Response.error();
  }
}

async function page(request) {
  try {
    const answer = await fetch(request);
    // Tailscale answers by itself when the computer is on but GoldSeeker is closed.
    if (![502, 503, 504].includes(answer.status)) return answer;
  } catch {
    // no connection to the computer
  }
  return (await caches.match(OFFLINE)) ?? Response.error();
}

self.addEventListener("fetch", (event) => {
  const { request } = event;
  const url = new URL(request.url);
  if (request.method !== "GET" || url.origin !== self.location.origin || url.pathname.startsWith("/api/")) return;
  if (url.pathname.startsWith(BUILD_FILES)) event.respondWith(buildFile(request));
  else if (url.pathname.startsWith("/icons/")) event.respondWith(icon(request));
  else if (request.mode === "navigate") event.respondWith(page(request));
});

// A message from the owner's computer. It is opened here, on the device: whoever carried it cannot read it.
self.addEventListener("push", (event) => {
  let m = {};
  try {
    m = event.data.json();
  } catch {
    // shown without details: a phone turns notifications off for an app that receives one and shows nothing
  }
  if ("setAppBadge" in self.navigator && Number.isInteger(m.unread)) event.waitUntil(self.navigator.setAppBadge(m.unread).catch(() => undefined));
  event.waitUntil(
    self.registration.showNotification(m.title || "GoldSeeker", {
      body: m.body || "Άνοιξε την εφαρμογή για λεπτομέρειες.",
      icon: "/icons/icon-192.png",
      lang: "el",
      data: { link: m.link },
    }),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const link = event.notification.data?.link;
  // Only a page of this app.
  const url = typeof link === "string" && /^\/(?![/\\])/.test(link) ? link : "/notifications";
  event.waitUntil(
    (async () => {
      const open = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
      if (open.length === 0) return self.clients.openWindow(url);
      open[0].postMessage({ open: url });
      await open[0].focus();
    })(),
  );
});
