// GoldSeeker by itself inside the phone: the page's side. The program (Python) runs in a Web Worker (phone/worker.js)
// and answers what a server would. The owner's data goes only to that worker, and locked to their private repository.
import { NOTIFICATIONS_CHANGED, REFRESH } from "./events";
import { BASE, PHONE } from "./where";

export interface PhoneEntry {
  at: string;
  lines: string[];
  fits?: boolean; // false: the computer changed the same thing too
}

export interface PhoneResult extends PhoneEntry {
  n: number;
  done_at: string;
  ok: boolean;
  why: string | null;
}

export interface PhoneView {
  paired: boolean;
  ready: boolean;
  trial: boolean;
  base: string | null;
  pc_version: string | null;
  version: string;
  waiting: PhoneEntry[];
  results: PhoneResult[];
}

export interface PhoneState {
  stage: "off" | "download" | "open" | "running" | "failed" | "elsewhere"; // elsewhere: opened later in another tab, which goes on
  step: "engine" | "packages" | "app";
  download: { done: number; total: number } | null;
  problem: string | null; // why it did not open
  view: PhoneView | null;
  syncing: boolean;
  syncError: string | null;
  refused: boolean; // the key of GitHub is not valid any more, or the computer has another link: the code must be read again
  looked: number | null; // the last time the repository answered
  scanning: boolean;
  scanEnd: "taken" | "newer" | "failed" | null; // newer: a copy of the computer came while it ran, and that one stayed
  full: boolean; // the phone has no room for what is written
  newer: boolean; // another version of the program is on the phone, ready
  over: boolean; // the link was closed on the computer
}

let state: PhoneState = {
  stage: "off", step: "engine", download: null, problem: null, view: null, syncing: false, syncError: null, refused: false, looked: null,
  scanning: false, scanEnd: null, full: false, newer: false, over: false,
};
const START = state;
const listeners = new Set<() => void>();

function set(change: Partial<PhoneState>) {
  state = { ...state, ...change };
  listeners.forEach((l) => l());
}

export const phoneState = () => state;
export const phoneStart = () => START;
export function onPhone(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

// ---- the engine

let engine: Worker | null = null;
let compiled: unknown; // the engine's compiled parts, which the second one uses too
let count = 0;
const waiting = new Map<number, { ok: (v: unknown) => void; no: (e: Error) => void }>();

const newWorker = () => new Worker(`${BASE}/engine/worker.js`, { type: "module" });

function rpc<T>(op: string, more: Record<string, unknown> = {}): Promise<T> {
  return new Promise<T>((ok, no) => {
    if (!engine) return no(new Error("not open"));
    const id = ++count;
    waiting.set(id, { ok: ok as (v: unknown) => void, no });
    engine.postMessage({ id, op, ...more });
  });
}

let opened: () => void = () => undefined;
const isOpen = new Promise<void>((ok) => {
  opened = ok;
});

/** What `fetch` does on the computer. Calls made while the engine opens wait for it. */
export async function ask(path: string, init: RequestInit = {}): Promise<Response> {
  await isOpen;
  const url = new URL(path, window.location.origin);
  const headers = new Headers(init.headers);
  let body: Uint8Array | null = null;
  if (init.body != null) {
    const made = new Response(init.body); // a form writes its own boundary, once
    const kind = made.headers.get("content-type");
    if (kind && !headers.has("content-type")) headers.set("content-type", kind);
    body = new Uint8Array(await made.arrayBuffer());
  }
  const r = await rpc<{ status: number; headers: string; body: Uint8Array<ArrayBuffer>; changed: boolean }>("call", {
    method: init.method ?? "GET", path: url.pathname, query: url.search.slice(1), headers: JSON.stringify(Object.fromEntries(headers)), body,
  });
  if (r.changed) {
    void look();
    pushSoon();
  }
  return new Response([204, 304].includes(r.status) ? null : r.body, { status: r.status, headers: JSON.parse(r.headers) as Record<string, string> });
}

const refreshPages = () => window.dispatchEvent(new Event(REFRESH));

async function look() {
  set({ view: await rpc<PhoneView>("view") });
}

// ---- the link with the computer

let pushTimer = 0;
let again = false;
let busy: Promise<void> | null = null;

class Said extends Error {
  kind: string | null;
  constructor(text: string, kind: string | null) {
    super(text);
    this.kind = kind;
  }
}

const message = (e: unknown) => (e instanceof Error ? e.message : String(e));

function pushSoon() {
  window.clearTimeout(pushTimer);
  pushTimer = window.setTimeout(() => void sync(), 3000);
}

/** Look for a newer copy of the computer, then send what was written here. */
export function sync(always = false): Promise<void> {
  if (busy) {
    again = true;
    return busy;
  }
  busy = run(always).finally(() => {
    busy = null;
    if (!again) return;
    again = false;
    void sync();
  });
  return busy;
}

async function run(always: boolean) {
  if (!state.view?.paired) return;
  set({ syncing: true });
  try {
    const got = await rpc<string>("pull");
    if (got !== "same") {
      await look();
      if (got === "over") {
        set({ over: true, syncError: null, refused: false });
        return;
      }
      refreshPages();
    }
    await rpc("push", { always: always || got === "taken" });
    set({ looked: Date.now(), syncError: null, refused: false });
  } catch (e) {
    set({ syncError: message(e), refused: e instanceof Said && e.kind === "refused" });
  } finally {
    set({ syncing: false });
  }
}

export async function pair(text: string) {
  set({ view: await rpc<PhoneView>("do", { what: "pair", value: text }), over: false, syncError: null, refused: false });
  await sync(true);
}

export async function trial() {
  set({ view: await rpc<PhoneView>("do", { what: "trial" }), over: false });
}

export async function wipe() {
  const v = await rpc<PhoneView>("do", { what: "wipe" });
  set({ view: v, looked: null, syncError: null, refused: false, over: false, scanEnd: null });
}

// ---- the long work, in an engine of its own that ends with it

const CUT = "goldseeker.phone.scan"; // still there when the app opens: the phone closed it in the middle
const LIMIT = 8 * 60_000; // for each part
const later: string[] = [];
let working = false;
let second: Worker | null = null;

function cutShort(): boolean {
  try {
    const at = Number(localStorage.getItem(CUT) ?? 0);
    return at > 0 && Date.now() - at < 3 * 3600_000;
  } catch {
    return false;
  }
}

const mark = (on: boolean) => {
  try {
    if (on) localStorage.setItem(CUT, String(Date.now()));
    else localStorage.removeItem(CUT);
  } catch {}
};

type Made = { db?: Uint8Array<ArrayBuffer>; pictures?: string; failed?: string; step?: string };

/** `due`, or `scan:` and its number: a scan, and then the pictures of the market. `pictures`, `force`: only those. */
export async function work(job: string): Promise<void> {
  if (working) {
    if (!later.includes(job)) later.push(job);
    return;
  }
  working = true;
  const scan = job === "due" || job.startsWith("scan:");
  let awake: WakeLockSentinel | null = null;
  if (scan) {
    set({ scanning: true, scanEnd: null });
    mark(true);
    awake = await navigator.wakeLock?.request("screen").catch(() => null) ?? null; // a phone that sleeps stops everything
  }
  const from = await rpc<{ files: Record<string, Uint8Array<ArrayBuffer>>; upto: number; base: string | null }>("copy").catch(() => null);
  second = from && state.stage === "running" ? newWorker() : null;
  /** What the second engine hands over next. Null: it failed or took too long. */
  const next = () =>
    new Promise<Made | null>((ok) => {
      if (!second) return ok(null);
      const stop = window.setTimeout(() => ok(null), LIMIT);
      const end = (made: Made | null) => {
        window.clearTimeout(stop);
        ok(made);
      };
      second.onerror = () => end(null);
      second.onmessage = ({ data }: MessageEvent<Made>) => {
        if (data.db || data.pictures) end(data);
        else if (data.failed) {
          console.error(data.failed);
          end(null);
        }
      };
    });
  let made = next();
  second?.postMessage(
    { work: true, scan: scan ? job : null, pictures: job === "force" ? "force" : "due", files: from?.files, compiled },
    Object.values(from?.files ?? {}).map((f) => f.buffer),
  );
  if (scan) {
    const got = await made;
    made = got ? next() : Promise.resolve(null);
    const answer = await rpc<PhoneState["scanEnd"]>("take", { db: got?.db ?? null, upto: from?.upto ?? 0, base: from?.base ?? null }).catch(() => null);
    const scanEnd = answer ?? "failed";
    if (answer) mark(false); // it is written down there now, also that it was lost
    void awake?.release().catch(() => undefined);
    set({ scanning: false, scanEnd });
    refreshPages();
    void tick();
  }
  await rpc("pictures", { text: (await made)?.pictures ?? null }).catch(() => undefined);
  second?.terminate();
  second = null;
  working = false;
  if (scan && later.includes("pictures")) later.splice(later.indexOf("pictures"), 1); // they have just come
  refreshPages();
  const following = later.shift();
  if (following) void work(following);
}

async function scanIfDue() {
  if (working || !state.view?.ready || document.hidden || !navigator.onLine || cutShort()) return;
  if (await rpc<boolean>("due").catch(() => false)) await work("due");
}

/** The owner's stops, reminders, prices. Not during a scan: what it brings back takes the place of what is here. */
async function tick() {
  if (document.hidden || state.scanning) return;
  await rpc("tick", { online: navigator.onLine }).catch(() => undefined);
  window.dispatchEvent(new Event(NOTIFICATIONS_CHANGED)); // the shell asks whether the prices are newer
}

// ---- the program itself: kept on the phone, newer versions

let worker: ServiceWorkerRegistration | null = null;

function watch(r: ServiceWorkerRegistration) {
  worker = r;
  const see = () => {
    if (r.waiting && navigator.serviceWorker.controller) set({ newer: true });
  };
  const follow = () => r.installing?.addEventListener("statechange", see);
  see();
  follow();
  r.addEventListener("updatefound", follow);
}

/** The first time the whole program comes down, with its progress. After that it opens from the phone, at once: a newer version comes
 * in meanwhile, and nothing here may wait for it (`register` does). */
async function keepProgram() {
  if (!("serviceWorker" in navigator)) return;
  const own = navigator.serviceWorker;
  own.addEventListener("message", ({ data }: MessageEvent<{ download?: PhoneState["download"] }>) => {
    if (data?.download && state.stage === "download") set({ download: data.download });
  });
  const taken = new Promise<void>((ok) => own.addEventListener("controllerchange", () => ok(), { once: true }));
  const soon = () => new Promise<void>((ok) => window.setTimeout(ok, 3000));
  const had = await own.getRegistration(`${BASE}/`);
  if (had?.active) {
    watch(had);
    void had.update().catch(() => undefined);
    if (own.controller) return;
    had.active.postMessage("claim");
    return Promise.race([taken, soon()]);
  }
  set({ stage: "download" });
  const r = await own.register(`${BASE}/sw.js`, { scope: `${BASE}/`, updateViaCache: "none" });
  watch(r);
  if (own.controller) return;
  const failed = new Promise<void>((ok) => r.installing?.addEventListener("statechange", (e) => (e.target as ServiceWorker).state === "redundant" && ok()));
  await Promise.race([taken, failed, own.ready.then(soon)]);
}

/** When the app does not open any more: nothing of it stays on this phone, and it starts from the beginning. */
export async function startOver() {
  engine?.terminate();
  second?.terminate();
  await new Promise<void>((ok) => {
    const gone = indexedDB.deleteDatabase("goldseeker");
    gone.onsuccess = gone.onerror = gone.onblocked = () => ok();
  });
  mark(false);
  window.location.reload();
}

export function takeNewer() {
  if (!worker?.waiting) return window.location.reload();
  navigator.serviceWorker.addEventListener("controllerchange", () => window.location.reload(), { once: true });
  worker.waiting.postMessage("take-over");
}

type Message = {
  id?: number; value?: unknown; error?: string; kind?: string | null; // the answer to a question
  step?: PhoneState["step"]; opened?: PhoneView; compiled?: unknown; failed?: string; heavy?: string[]; full?: boolean; elsewhere?: boolean;
};

let begun = false;

/** The app opened later in another tab, and that one goes on. Nothing of this one may write any more. */
function stop() {
  engine?.terminate();
  second?.terminate();
  engine = second = null;
  if (state.scanning) mark(false); // the other one may look at the market
  set({ stage: "elsewhere", scanning: false });
}

/** The first page is `<folder>/`. Next.js writes its address without the last slash, and that one is outside the app: opened
 * again there without internet (iOS does it when it needed the memory) it would not come. */
function wholeAddress() {
  for (const write of ["pushState", "replaceState"] as const) {
    const real = window.history[write].bind(window.history);
    window.history[write] = (data, unused, url) => {
      const to = url == null ? null : new URL(url, window.location.href);
      real(data, unused, to?.pathname === BASE ? `${BASE}/${to.search}${to.hash}` : url);
    };
  }
  window.history.replaceState(window.history.state, "", window.location.href); // it may have come here from another page
}

export async function open() {
  if (!PHONE || begun) return;
  begun = true;
  wholeAddress();
  if ("BroadcastChannel" in window) {
    const tabs = new BroadcastChannel("goldseeker");
    tabs.onmessage = stop;
    tabs.postMessage("open");
  }
  try {
    await keepProgram();
  } catch (e) {
    console.error(e); // it still opens, from the internet
  }
  set({ stage: "open", download: null });
  void navigator.storage?.persist?.().catch(() => false);
  engine = newWorker();
  engine.onerror = (e) => set({ stage: "failed", problem: e.message || null });
  engine.onmessage = ({ data }: MessageEvent<Message>) => {
    if (data.id !== undefined) {
      const w = waiting.get(data.id);
      waiting.delete(data.id);
      if (data.error) w?.no(new Said(data.error, data.kind ?? null));
      else w?.ok(data.value);
    } else if (data.step) set({ step: data.step });
    else if (data.heavy) data.heavy.forEach((job) => void work(job));
    else if (data.full !== undefined) set({ full: data.full });
    else if (data.elsewhere) stop();
    else if (data.compiled) compiled = data.compiled;
    else if (data.failed) set({ stage: "failed", problem: data.failed });
    else if (data.opened) {
      set({ stage: "running", view: data.opened });
      opened();
      void sync().then(tick).then(scanIfDue);
    }
  };
  engine.postMessage({ open: true });

  window.setInterval(() => {
    if (state.stage === "running") void tick();
  }, 60_000);
  window.setInterval(() => {
    if (!document.hidden && state.stage === "running") void sync().then(scanIfDue);
  }, 2 * 60_000);
  window.setInterval(() => void worker?.update().catch(() => undefined), 3600_000);
  document.addEventListener("visibilitychange", () => {
    if (state.stage !== "running") return;
    if (document.hidden) void rpc("keep").catch(() => undefined);
    void sync().then(tick).then(scanIfDue); // leaving: what was written goes now, coming back: what is new comes
    if (!document.hidden) void worker?.update().catch(() => undefined);
  });
  window.addEventListener("online", () => void sync());
}
