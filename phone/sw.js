// The whole program stays on the phone, so that it opens without internet. Only the program: the owner's data is
// never in here. A newer version comes in quietly and takes over when the owner says so.
const VERSION = "__VERSION__";
const CACHE = `goldseeker-phone-${VERSION}`;
const ROOT = new URL("./", self.location).pathname;
const FIRST = `${ROOT.slice(0, -1)}.txt`; // the first page as Next.js asks for it: one step outside the folder
const AT_ONCE = 6;
// What the engine may talk to. A worker does not follow the rules of its page, only the ones that come with its own file.
const ENGINE = "engine/worker.js";
const RULES = "default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; connect-src 'self' __HOSTS__";

const tell = async (message) => {
  for (const c of await self.clients.matchAll({ includeUncontrolled: true, type: "window" })) c.postMessage(message);
};

const hex = (buffer) => [...new Uint8Array(buffer)].map((b) => b.toString(16).padStart(2, "0")).join("");

async function fill() {
  const list = await (await fetch(`${ROOT}files.json?v=${VERSION}`, { cache: "no-store" })).json();
  if (list.version !== VERSION) throw new Error("The list is of another version");
  const cache = await caches.open(CACHE);
  const older = [];
  for (const name of await caches.keys()) if (name.startsWith("goldseeker-phone-")) older.push(await caches.open(name));
  const todo = Object.entries(list.files);
  const total = todo.reduce((n, [, f]) => n + f.size, 0);
  let done = 0;
  const one = async () => {
    for (let next = todo.shift(); next; next = todo.shift()) {
      const [path, f] = next;
      const url = ROOT + path;
      let kept = null;
      for (const c of older) {
        const r = await c.match(url);
        if (r?.headers.get("x-goldseeker-hash") === f.hash) kept = r;
        if (kept) break;
      }
      if (!kept) {
        const r = await fetch(`${url}?v=${f.hash.slice(0, 16)}`, { cache: "no-store" });
        const body = await r.arrayBuffer();
        if (!r.ok || hex(await crypto.subtle.digest("SHA-256", body)) !== f.hash) throw new Error(`Not whole: ${path}`);
        kept = new Response(body, { headers: { "content-type": f.type, "x-goldseeker-hash": f.hash } });
      }
      await cache.put(url, kept);
      done += f.size;
      await tell({ download: { done, total } });
    }
  };
  await Promise.all(Array.from({ length: AT_ONCE }, one));
}

self.addEventListener("install", (event) => event.waitUntil(fill()));

self.addEventListener("activate", (event) =>
  event.waitUntil(
    (async () => {
      for (const name of await caches.keys()) if (name.startsWith("goldseeker-phone-") && name !== CACHE) await caches.delete(name);
      await self.clients.claim();
    })(),
  ),
);

self.addEventListener("message", (event) => {
  if (event.data === "take-over") self.skipWaiting();
  if (event.data === "claim") event.waitUntil(self.clients.claim()); // a page that was opened past it
});

async function answer(request, path) {
  const cache = await caches.open(CACHE);
  for (const p of request.mode === "navigate" ? [path === ROOT ? `${ROOT}index.html` : `${path.replace(/\/$/, "")}.html`, `${ROOT}404.html`] : [path]) {
    const r = await cache.match(p);
    if (r && p === ROOT + ENGINE) return new Response(r.body, { headers: { "content-type": r.headers.get("content-type"), "content-security-policy": RULES } });
    if (r) return r;
  }
  return fetch(request);
}

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  const path = url.pathname === FIRST ? `${ROOT}index.txt` : url.pathname;
  if (event.request.method !== "GET" || url.origin !== self.location.origin || !path.startsWith(ROOT)) return;
  event.respondWith(answer(event.request, path));
});
