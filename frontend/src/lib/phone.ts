// GoldSeeker by itself inside the phone: the page's side. The program (Python) runs in a Web Worker (phone/worker.js)
// and answers what a server would. The owner's data goes only to that worker, and locked to their private repository.
import { REFRESH } from "./events";
import { BASE, PHONE } from "./where";

export interface PhoneEntry {
  at: string;
  lines: string[];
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
  stage: "off" | "download" | "open" | "running" | "failed";
  step: "engine" | "packages" | "app";
  download: { done: number; total: number } | null;
  problem: string | null; // why it did not open
  view: PhoneView | null;
  syncing: boolean;
  syncError: string | null;
  looked: number | null; // the last time the repository answered
  scanning: boolean;
  scanFailed: boolean;
  newer: boolean; // another version of the program is on the phone, ready
  over: boolean; // the link was closed on the computer
}

let state: PhoneState = {
  stage: "off", step: "engine", download: null, problem: null, view: null, syncing: false, syncError: null, looked: null,
  scanning: false, scanFailed: false, newer: false, over: false,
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
        set({ over: true, syncError: null });
        return;
      }
      refreshPages();
    }
    await rpc("push", { always: always || got === "taken" });
    set({ looked: Date.now(), syncError: null });
  } catch (e) {
    set({ syncError: message(e) });
  } finally {
    set({ syncing: false });
  }
}

export async function pair(text: string) {
  set({ view: await rpc<PhoneView>("do", { what: "pair", value: text }), over: false, syncError: null });
  await sync(true);
}

export async function trial() {
  set({ view: await rpc<PhoneView>("do", { what: "trial" }), over: false });
}

export async function wipe() {
  const v = await rpc<PhoneView>("do", { what: "wipe" });
  set({ view: v, looked: null, syncError: null, over: false });
}

// ---- the scan, in an engine of its own that ends with it

const CUT = "goldseeker.phone.scan"; // still there when the app opens: the phone closed it in the middle
const LIMIT = 15 * 60_000;
const later: string[] = [];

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

export async function work(jobs: string[]): Promise<void> {
  if (state.scanning) {
    later.push(...jobs.filter((j) => !later.includes(j) && j !== "due"));
    return;
  }
  set({ scanning: true, scanFailed: false });
  mark(true);
  let db: Uint8Array<ArrayBuffer> | null = null;
  const from = await rpc<{ files: Record<string, Uint8Array>; upto: number; base: string | null }>("copy").catch(() => null);
  if (from) {
    const second = newWorker();
    db = await new Promise((ok) => {
      const stop = window.setTimeout(() => ok(null), LIMIT);
      const end = (v: Uint8Array<ArrayBuffer> | null) => {
        window.clearTimeout(stop);
        ok(v);
      };
      second.onmessage = ({ data }: MessageEvent<{ db?: Uint8Array<ArrayBuffer>; failed?: string }>) => {
        if (data.db) end(data.db);
        else if (data.failed) {
          console.error(data.failed);
          end(null);
        }
      };
      second.onerror = () => end(null);
      second.postMessage({ work: jobs, files: from.files, compiled });
    });
    second.terminate();
    await rpc("take", { db, upto: from.upto, base: from.base }).catch(() => undefined);
  }
  mark(false);
  set({ scanning: false, scanFailed: db === null });
  refreshPages();
  if (later.length) void work(later.splice(0));
}

async function scanIfDue() {
  if (state.scanning || !state.view?.ready || document.hidden || !navigator.onLine || cutShort()) return;
  if (await rpc<boolean>("due")) await work(["due"]);
}

// ---- the program itself: kept on the phone, newer versions

let worker: ServiceWorkerRegistration | null = null;

function watch(r: ServiceWorkerRegistration) {
  worker = r;
  const see = () => {
    if (r.waiting && navigator.serviceWorker.controller) set({ newer: true });
  };
  see();
  r.addEventListener("updatefound", () => r.installing?.addEventListener("statechange", see));
}

/** The first time the whole program comes down, with its progress. After that it opens from the phone. */
async function keepProgram() {
  if (!("serviceWorker" in navigator)) return;
  const own = navigator.serviceWorker;
  own.addEventListener("message", ({ data }: MessageEvent<{ download?: PhoneState["download"] }>) => {
    if (data?.download && state.stage === "download") set({ download: data.download });
  });
  const r = await own.register(`${BASE}/sw.js`, { scope: `${BASE}/`, updateViaCache: "none" });
  watch(r);
  if (own.controller) return;
  set({ stage: "download" });
  await new Promise<void>((ok) => {
    own.addEventListener("controllerchange", () => ok(), { once: true });
    r.installing?.addEventListener("statechange", (e) => (e.target as ServiceWorker).state === "redundant" && ok());
  });
}

export function takeNewer() {
  if (!worker?.waiting) return window.location.reload();
  navigator.serviceWorker.addEventListener("controllerchange", () => window.location.reload(), { once: true });
  worker.waiting.postMessage("take-over");
}

let begun = false;

export async function open() {
  if (!PHONE || begun) return;
  begun = true;
  try {
    await keepProgram();
  } catch (e) {
    console.error(e); // it still opens, from the internet
  }
  set({ stage: "open", download: null });
  void navigator.storage?.persist?.().catch(() => false);
  engine = newWorker();
  engine.onerror = (e) => set({ stage: "failed", problem: e.message || null });
  engine.onmessage = ({ data }: MessageEvent<{ id?: number; value?: unknown; error?: string; step?: PhoneState["step"]; opened?: PhoneView; compiled?: unknown; failed?: string; heavy?: string[] }>) => {
    if (data.id !== undefined) {
      const w = waiting.get(data.id);
      waiting.delete(data.id);
      if (data.error) w?.no(new Error(data.error));
      else w?.ok(data.value);
    } else if (data.step) set({ step: data.step });
    else if (data.heavy) void work(data.heavy);
    else if (data.compiled) compiled = data.compiled;
    else if (data.failed) set({ stage: "failed", problem: data.failed });
    else if (data.opened) {
      set({ stage: "running", view: data.opened });
      opened();
      void sync().then(scanIfDue);
    }
  };
  engine.postMessage({ open: true });

  window.setInterval(() => {
    if (!document.hidden && state.stage === "running") void rpc("tick").catch(() => undefined);
  }, 60_000);
  window.setInterval(() => {
    if (!document.hidden && state.stage === "running") void sync().then(scanIfDue);
  }, 2 * 60_000);
  window.setInterval(() => void worker?.update().catch(() => undefined), 3600_000);
  document.addEventListener("visibilitychange", () => {
    if (state.stage !== "running") return;
    void sync().then(scanIfDue); // leaving: what was written goes now, coming back: what is new comes
    if (!document.hidden) void worker?.update().catch(() => undefined);
  });
  window.addEventListener("online", () => void sync());
}
