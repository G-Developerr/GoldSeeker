// The engine of GoldSeeker on a phone: Python (Pyodide) with the same program that runs on the computer.
// Two kinds: the one that answers the page, and a second one that lives only as long as the long work of a scan.
import { loadPyodide } from "./pyodide.mjs";

const PACKAGES = ["fastapi", "sqlalchemy", "cryptography", "argon2-cffi", "httpx", "jiter", "markupsafe", "tzdata", "pydantic"];
const here = (name) => new URL(`./${name}`, import.meta.url).href;
let py;

/** Something that the owner is told, in Greek. `kind`: full (no room), refused (the key of GitHub), elsewhere, or nothing. */
class Said extends Error {
  constructor(text, kind = null) {
    super(text);
    this.kind = kind;
  }
}

// ---- the compiled parts: the second engine takes them from the first, so they are in the memory once

const { instantiate, instantiateStreaming } = WebAssembly;
const compiled = new Map();

async function once(key, source, imports, first) {
  const had = compiled.get(key);
  if (had) return { module: had, instance: await instantiate(had, imports) };
  const made = await first(source, imports);
  compiled.set(key, made.module);
  return made;
}

const hash = async (bytes) => new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)).join();
WebAssembly.instantiateStreaming = (source, imports) => {
  if (compiled.has("engine")) Promise.resolve(source).then((r) => r.body?.cancel()).catch(() => undefined); // not needed again
  return once("engine", source, imports, instantiateStreaming);
};
WebAssembly.instantiate = async (source, imports) =>
  source instanceof WebAssembly.Module ? instantiate(source, imports) : once(await hash(source), source, imports, instantiate);

// ---- what stays on the device: `data` (every file of the app), `blob:<number>` (pieces of the computer's copy), `owner`

const idb = (mode, act) =>
  new Promise((ok, no) => {
    const open = indexedDB.open("goldseeker", 1);
    open.onupgradeneeded = () => open.result.createObjectStore("files");
    open.onerror = () => no(open.error);
    open.onsuccess = () => {
      const t = open.result.transaction("files", mode);
      const r = act(t.objectStore("files"));
      t.oncomplete = () => (open.result.close(), ok(r?.result));
      t.onerror = t.onabort = () => (open.result.close(), no(t.error ?? r?.error));
    };
  });

const pause = (ms) => new Promise((ok) => setTimeout(ok, ms));
const noRoom = (e) => e?.name === "QuotaExceededError";
/** An iPhone that comes back from the background may lose its storage for some seconds. */
async function store(mode, act) {
  for (const wait of [500, 1500, 3000]) {
    try {
      return await idb(mode, act);
    } catch (e) {
      if (noRoom(e)) throw e;
      await pause(wait);
    }
  }
  return idb(mode, act);
}
const read = (key) => store("readonly", (s) => s.get(key));

function filesNow() {
  fn("checkpoint")();
  const files = {};
  for (const n of py.FS.readdir("/data")) {
    if (n[0] === "." || /-(wal|shm|journal)$|^(next|scan)\.db$|\.tmp$/.test(n)) continue;
    if (py.FS.isFile(py.FS.stat(`/data/${n}`).mode)) files[n] = py.FS.readFile(`/data/${n}`);
  }
  return files;
}

const put = (files) => {
  for (const n in files ?? {}) py.FS.writeFile(`/data/${n}`, files[n]);
};

// The app may be open twice, for example in two tabs. The one that opened last writes, and the other one stops.
let mine = crypto.randomUUID();
const claim = () => store("readwrite", (s) => s.put(mine, "owner")).catch(async () => (mine = await read("owner")));
const ELSEWHERE = "Το GoldSeeker άνοιξε και αλλού σε αυτή τη συσκευή. Συνέχισε εκεί.";

function stopped() {
  postMessage({ elsewhere: true });
  return new Said(ELSEWHERE, "elsewhere");
}

async function onlyOne() {
  if ((await read("owner")) !== mine) throw stopped();
}

let full = false; // the last time there was no room
let keptAt = 0;
function room(none) {
  if (full !== none) postMessage({ full: (full = none) });
}

/** Everything as it is now, into the browser's own storage. */
async function keep() {
  const files = filesNow();
  let ours = false;
  try {
    await store("readwrite", (s) => {
      s.get("owner").onsuccess = ({ target }) => {
        ours = target.result === mine;
        if (ours) s.put(files, "data");
      };
    });
  } catch (e) {
    console.warn(e);
    room(noRoom(e));
    throw noRoom(e)
      ? new Said("Το κινητό δεν έχει άλλο χώρο, οπότε αυτό δεν κρατήθηκε. Σβήσε κάτι που δεν χρειάζεσαι, π.χ. βίντεο, και δοκίμασε ξανά.", "full")
      : new Said("Το κινητό δεν μπόρεσε να το κρατήσει. Κλείσε εντελώς το GoldSeeker, άνοιξέ το και δοκίμασε ξανά.", "full");
  }
  if (!ours) throw stopped();
  room(false);
  keptAt = Date.now();
  fn("kept")();
}

let behind = false; // here is something that was not kept: nothing else happens before it is gone

/** Everything here as the browser has it. */
async function back() {
  behind = true;
  const files = await read("data");
  fn("empty")();
  put(files);
  fn("again")();
  behind = false;
}

/** An action counts only when it has been kept. When that fails, or the action breaks in the middle, everything here goes back to
 * what is kept: it is never sent, and the owner is told that it did not happen. */
async function kept(act) {
  try {
    const out = await act();
    if (fn("dirty")()) await keep();
    return out;
  } catch (e) {
    if (!(e instanceof Said) || e.kind === "full") await back().catch(console.warn);
    throw e;
  }
}

const NOT_NOW = "Το κινητό δεν φτάνει τώρα τα δεδομένα του. Περίμενε λίγο και δοκίμασε ξανά.";

/** Nothing of the owner stays on the device, or everything does. */
async function erased() {
  try {
    await store("readwrite", (s) => (s.clear(), s.put(mine, "owner")));
  } catch (e) {
    console.warn(e);
    await back().catch(console.warn);
    throw new Said(NOT_NOW);
  }
  await keep().catch(() => undefined);
}

async function engine(files) {
  postMessage({ step: "engine" });
  py = await loadPyodide({ indexURL: here("") });
  postMessage({ step: "packages" });
  await py.loadPackage(PACKAGES, { messageCallback: () => undefined });
  const zip = await fetch(here("goldseeker.zip"));
  if (!zip.ok) throw new Error(`goldseeker.zip ${zip.status}`);
  py.unpackArchive(await zip.arrayBuffer(), "zip", { extractDir: "/gs" });
  py.FS.mkdirTree("/data");
  put(await files());
  postMessage({ step: "app" });
  const boot = await fetch(here("boot.py"));
  await py.runPythonAsync(await boot.text());
}

const known = {};
const fn = (name) => (known[name] ??= py.globals.get(name));

/** One of the ACTS of boot.py. */
function ask(what, ...given) {
  const d = JSON.parse(fn("ask")(what, ...given));
  if (d.error) throw new Said(d.error);
  return d.ok;
}

// ---- the owner's private repository, as backend/app/providers/data_repo.py uses it on the computer

const GITHUB = "https://api.github.com";
const LONGEST = 120_000;
const AT_ONCE = 6;
const MOST = 4 * 1024 * 1024; // new files in one request
const AGAIN = "Ξαναδοκιμάζω μόνο μου.";
const NOBODY = { name: "GoldSeeker", email: "app@goldseeker.invalid" };

/** The answer (bytes when `raw`), or null when GitHub does not find what the request is about. */
async function github(v, method, path, body, raw, second = false) {
  let r, bytes;
  try {
    r = await fetch(`${GITHUB}/repos/${v.repo}${path}`, {
      method,
      cache: "no-store",
      headers: { accept: raw ? "application/vnd.github.raw+json" : "application/vnd.github+json", authorization: `Bearer ${v.token}`, "x-github-api-version": "2022-11-28" },
      body: body ? JSON.stringify(body) : undefined,
      signal: AbortSignal.timeout(LONGEST),
    });
    bytes = new Uint8Array(await r.arrayBuffer());
  } catch {
    throw new Said("Δεν υπάρχει σύνδεση στο ίντερνετ. Ό,τι έγραψες μένει εδώ και φεύγει μόλις γυρίσει.");
  }
  const slower = () => r.headers.get("x-ratelimit-remaining") === "0" || r.headers.has("retry-after") || /rate limit/i.test(new TextDecoder().decode(bytes));
  if (r.status >= 500 || r.status === 429 || (r.status === 403 && slower())) throw new Said(`Το GitHub είναι απασχολημένο τώρα. ${AGAIN}`);
  const no = r.status === 403 || (r.status === 404 && !path.startsWith("/git/blobs/"));
  if (no && !second) return pause(1500).then(() => github(v, method, path, body, raw, true)); // GitHub says so now and then for a moment
  if (no || r.status === 401)
    throw new Said("Το GitHub δεν δέχεται πια το κλειδί της σύνδεσης. Στον υπολογιστή, στη σελίδα «Κινητό & τάμπλετ», δείξε ξανά τον κωδικό και σκάναρέ τον.", "refused");
  if (r.status === 404 || (r.status === 422 && path === "/git/trees")) return null;
  if (!r.ok) throw new Said(`Το GitHub δεν το δέχτηκε (σφάλμα ${r.status}). ${AGAIN}`);
  if (raw) return bytes;
  try {
    return JSON.parse(new TextDecoder().decode(bytes));
  } catch {
    throw new Said(`Το GitHub έδωσε απάντηση που δεν διαβάζεται. ${AGAIN}`);
  }
}

/** Branch -> what it holds now. */
const heads = async (v) => Object.fromEntries((await github(v, "GET", "/git/matching-refs/heads")).map((d) => [d.ref.slice("refs/heads/".length), d.object.sha]));

const NOT_WHOLE = `Το αντίγραφο δεν κατέβηκε ολόκληρο. ${AGAIN}`;
const unpacked = (text) => {
  try {
    return Uint8Array.from(atob(new TextDecoder().decode(text)), (c) => c.charCodeAt(0));
  } catch {
    throw new Said(NOT_WHOLE);
  }
};

/** Git's own number of a file: it tells whether every byte came. */
async function numberOf(bytes) {
  const start = new TextEncoder().encode(`blob ${bytes.length}\0`);
  const all = new Uint8Array(start.length + bytes.length);
  all.set(start);
  all.set(bytes, start.length);
  return [...new Uint8Array(await crypto.subtle.digest("SHA-1", all))].map((b) => b.toString(16).padStart(2, "0")).join("");
}

/** A file next to the main one. It comes down once and stays on the device, still locked. */
async function file(v, sha) {
  const had = await read(`blob:${sha}`);
  if (had) return had;
  const text = await github(v, "GET", `/git/blobs/${sha}`, null, true);
  if (!text || (await numberOf(text)) !== sha) throw new Said(NOT_WHOLE);
  const bytes = unpacked(text);
  await store("readwrite", (s) => s.put(bytes, `blob:${sha}`)).catch(() => undefined); // no room for it: it comes down again
  return bytes;
}

async function files(v, wanted) {
  const got = new Map();
  const todo = [...wanted];
  const some = async () => {
    for (let sha = todo.shift(); sha; sha = todo.shift()) got.set(sha, await file(v, sha));
  };
  await Promise.all(Array.from({ length: AT_ONCE }, some));
  return got;
}

/** Of the files on the device only these stay. */
const only = (some) =>
  store("readwrite", (s) => {
    s.getAllKeys().onsuccess = ({ target }) => {
      for (const k of target.result) if (k.startsWith("blob:") && !some.includes(k.slice(5))) s.delete(k);
    };
  }).catch(() => undefined);

let taken = null; // the copy that is already in

/** The main file of a branch, opened. over: the link was closed on the computer, and nothing is left here. */
async function look(v, sha, branch) {
  const text = await github(v, "GET", `/contents/data.bin?ref=${sha}`, null, true);
  return line(async () => {
    const d = ask("look", unpacked(text), branch);
    if (d.over) await erased();
    return d;
  });
}

/** The computer's newer copy, if there is one. */
async function pull() {
  await onlyOne();
  const v = await line(whole);
  if (!v.paired) return "same";
  const now = await heads(v);
  if (now.pc && now.pc === taken) return "same";
  let d = now.pc ? await look(v, now.pc, "pc") : { strange: true };
  if (d.strange) {
    // The computer has another link now, or none. The end of ours is written in a branch of its own.
    if (!now[v.over]) throw now.pc ? new Said(STRANGE, "refused") : new Said("Ο υπολογιστής δεν έχει στείλει ακόμα αντίγραφο.");
    d = await look(v, now[v.over], v.over);
  }
  if (d.strange) throw new Said(STRANGE, "refused");
  if (d.over) {
    taken = sent = null;
    return "over";
  }
  if (!d.same) {
    const got = await files(v, d.need);
    const r = await line(() => kept(() => ask("adopt", got)));
    if (r.strange) {
      await only([]); // one of those that were here is broken: the next time they all come again
      throw new Said(NOT_WHOLE);
    }
    if (!r.taken) return "same"; // another code was read meanwhile: its own look follows
    await only(d.keep);
  }
  taken = now.pc;
  return d.same ? "same" : "taken";
}

const STRANGE = "Ο υπολογιστής έχει ανοίξει καινούρια σύνδεση, και αυτή εδώ δεν ισχύει πια. Σκάναρε τον νέο κωδικό.";

let sent = null; // the last state of the entries that the repository has

const refused = () => new Said(`Το GitHub δεν δέχτηκε την αποστολή. ${AGAIN}`);

/** New files. Name -> the number that GitHub gave it. */
async function send(v, texts) {
  const out = {};
  const todo = Object.entries(texts);
  while (todo.length) {
    const some = [];
    for (let size = 0; todo.length && size < MOST; size += some.at(-1)[1].length) some.push(todo.shift());
    const made = await github(v, "POST", "/git/trees", { tree: some.map(([, content], i) => ({ path: String(i), mode: "100644", type: "blob", content })) });
    const numbers = Object.fromEntries((made?.tree ?? []).map((f) => [f.path, f.sha]));
    some.forEach(([name], i) => (out[name] = numbers[i]));
  }
  if (!Object.values(out).every((sha) => /^[0-9a-f]{40}$/.test(sha))) throw refused();
  return out;
}

/** What was written here, for the computer to find. */
async function push(always) {
  await onlyOne();
  if (!(await line(whole)).paired) return;
  let given = null;
  let again = false; // GitHub does not find what it had: everything once more
  for (;;) {
    const [v, out] = await line(() => [whole(), ask("out", given, again)]);
    if (out.texts) {
      given = await send(v, out.texts);
      again = false;
      continue;
    }
    const mark = `${v.device}:${out.mark}`;
    if (mark === sent && !always) return;
    const main = { path: "data.bin", mode: "100644", type: "blob", content: out.main };
    const tree = await github(v, "POST", "/git/trees", { tree: [main, ...out.files.map((sha) => ({ path: sha, mode: "100644", type: "blob", sha }))] });
    if (!tree) {
      if (again) throw refused();
      given = null;
      again = true;
      continue;
    }
    const { sha } = await github(v, "POST", "/git/commits", { message: "GoldSeeker", tree: tree.sha, parents: [], author: NOBODY, committer: NOBODY });
    const branch = `phone-${v.device}`;
    if (branch in (await heads(v))) await github(v, "PATCH", `/git/refs/heads/${branch}`, { sha, force: true });
    else await github(v, "POST", "/git/refs", { ref: `refs/heads/${branch}`, sha });
    sent = mark;
    return;
  }
}

// ---- one thing at a time

let last = Promise.resolve();
function line(act) {
  const mine = last.then(async () => {
    if (behind)
      await back().catch((e) => {
        console.warn(e);
        throw new Said(NOT_NOW, "full");
      });
    return act();
  });
  last = mine.catch(() => undefined);
  return mine;
}

const whole = () => ask("view");
const shown = () => ({ ...whole(), token: undefined }); // the page never needs the key

/** What the program itself wants done in the second engine. */
const wants = () => {
  const jobs = fn("heavy").toJs();
  fn("heavy").clear();
  if (jobs.length) postMessage({ heavy: jobs });
};

async function request({ method, path, query, headers, body }) {
  const [status, given, bytes, changed] = await fn("call")(method, path, query, headers, body ?? null);
  wants();
  return { status, headers: given, body: bytes, changed };
}

const ops = {
  async call(m) {
    const act = () => (m.method === "GET" ? request(m) : kept(() => request(m)));
    try {
      const r = await line(act);
      const lacks = r.status === 409 && JSON.parse(r.headers)["x-goldseeker-lacks"];
      if (!lacks) return r;
      // A paper whose contents are not here yet. Without internet the page shows the answer it already has: it says so.
      const got = await files(...(await line(() => [whole(), ask("blobs_of", lacks)]))).catch((e) => (e instanceof Said ? null : Promise.reject(e)));
      return got ? await line(() => (ask("bring", got), act())) : r;
    } catch (e) {
      if (!(e instanceof Said)) throw e;
      return { status: 507, headers: '{"content-type":"application/json"}', body: new TextEncoder().encode(JSON.stringify({ detail: e.message })), changed: false };
    }
  },
  view: () => line(shown),
  do: ({ what, value }) =>
    line(async () => {
      if (what === "wipe") {
        ask("wipe");
        await erased();
      } else await kept(() => ask(what, value ?? null));
      taken = sent = null;
      return shown();
    }),
  pull,
  push: ({ always }) => push(always),
  // Each one lets the pages in between. Some of them change nothing worth writing several MB for: that waits a little.
  async tick({ online }) {
    for (const job of online ? ["guard", "reminders", "prices"] : ["reminders"]) await line(() => fn("tick")(job));
    if (Date.now() - keptAt > 5 * 60_000) await ops.keep();
  },
  keep: () => line(() => (fn("dirty")() ? keep() : undefined)),
  due: () => line(() => ask("due")),
  copy: () => line(() => ({ files: filesNow(), upto: whole().n, base: whole().base })),
  take: ({ db, upto, base }) =>
    line(() =>
      kept(() => {
        if (db) py.FS.writeFile("/data/scan.db", db);
        return ask("take", upto, base ?? "");
      }),
    ),
  pictures: ({ text }) => line(() => ask("take_pictures", text ?? null)),
};

// ---- the second engine: a scan, then what takes minutes and nobody waits for

async function longWork(m) {
  for (const [key, module] of m.compiled ?? []) compiled.set(key, module);
  await engine(async () => m.files);
  if (m.scan) {
    fn("scan")(m.scan);
    const db = py.FS.readFile("/data/goldseeker.db");
    postMessage({ db }, [db.buffer]);
  } else fn("open_copy")();
  postMessage({ pictures: fn("pictures")(m.pictures === "force") });
}

let ready = null;
const failed = (e) => postMessage({ failed: String(e).slice(-2000) });

onmessage = async ({ data: m }) => {
  if (m.work) return longWork(m).catch(failed);
  if (m.open) {
    ready = engine(async () => (await claim(), read("data"))).then(async () => {
      const version = await fn("start")();
      await keep().catch(() => undefined); // no room: it opens all the same, and says so
      postMessage({ opened: shown(), version });
      try {
        postMessage({ compiled });
      } catch {} // a browser that does not hand them over: the second engine compiles its own
    });
    ready.catch(failed);
    return;
  }
  try {
    await ready;
    const value = await ops[m.op](m);
    postMessage({ id: m.id, value }, m.op === "copy" ? Object.values(value.files).map((f) => f.buffer) : []);
  } catch (e) {
    if (!(e instanceof Said)) console.error(e);
    postMessage({ id: m.id, error: e instanceof Said ? e.message : "Κάτι δεν πήγε καλά στο κινητό. Δοκίμασε ξανά.", kind: e.kind ?? null });
  }
};
