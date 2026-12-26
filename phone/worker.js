// The engine of GoldSeeker on a phone: Python (Pyodide) with the same program that runs on the computer.
// Two kinds: the one that answers the page, and a second one that lives only as long as a scan.
import { loadPyodide } from "./pyodide.mjs";

const PACKAGES = ["fastapi", "sqlalchemy", "cryptography", "argon2-cffi", "httpx", "jiter", "markupsafe", "tzdata", "pydantic"];
const here = (name) => new URL(`./${name}`, import.meta.url).href;
let py;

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

// ---- what stays on the device

const idb = (mode, act) =>
  new Promise((ok, no) => {
    const open = indexedDB.open("goldseeker", 1);
    open.onupgradeneeded = () => open.result.createObjectStore("files");
    open.onerror = () => no(open.error);
    open.onsuccess = () => {
      const t = open.result.transaction("files", mode);
      const r = act(t.objectStore("files"));
      t.oncomplete = () => (open.result.close(), ok(r.result));
      t.onerror = t.onabort = () => (open.result.close(), no(t.error));
    };
  });

function filesNow() {
  py.runPython("checkpoint()");
  const files = {};
  for (const n of py.FS.readdir("/data")) {
    if (n[0] === "." || /-(wal|shm|journal)$|^(next|scan)\.db$|\.tmp$/.test(n)) continue;
    if (py.FS.isFile(py.FS.stat(`/data/${n}`).mode)) files[n] = py.FS.readFile(`/data/${n}`);
  }
  return files;
}

const keep = () => {
  const files = filesNow();
  return idb("readwrite", (s) => s.put(files, "data"));
};

const put = (files) => {
  for (const n in files ?? {}) py.FS.writeFile(`/data/${n}`, files[n]);
};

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

const fn = (name) => py.globals.get(name);

// ---- the owner's private repository

const GITHUB = "https://api.github.com";

class Said extends Error {}

async function github(v, method, path, body, accept = "application/vnd.github+json") {
  let r;
  try {
    r = await fetch(`${GITHUB}/repos/${v.repo}${path}`, {
      method,
      cache: "no-store",
      headers: { accept, authorization: `Bearer ${v.token}`, "x-github-api-version": "2022-11-28" },
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new Said("Δεν υπάρχει σύνδεση στο ίντερνετ. Ό,τι έγραψες μένει εδώ και φεύγει μόλις γυρίσει.");
  }
  if (r.status === 401 || r.status === 403 || r.status === 404) {
    if (r.headers.get("x-ratelimit-remaining") === "0") throw new Said("Το GitHub ζητά αναμονή. Ξαναδοκιμάζω μόνο μου.");
    if (r.status !== 404 || !path.startsWith("/git/ref/"))
      throw new Said("Το GitHub δεν δέχεται πια το κλειδί της σύνδεσης. Κάνε ξανά τη σύνδεση από τον υπολογιστή.");
  } else if (r.status >= 500) throw new Said("Το GitHub δεν απάντησε. Ξαναδοκιμάζω μόνο μου.");
  return r;
}

const base64 = (bytes) => {
  let s = "";
  for (let i = 0; i < bytes.length; i += 32768) s += String.fromCharCode(...bytes.subarray(i, i + 32768));
  return btoa(s);
};

const head = async (v, branch) => {
  const r = await github(v, "GET", `/git/ref/heads/${branch}`);
  return r.ok ? (await r.json()).object.sha : null;
};

let taken = null; // the copy that is already in

/** The computer's newer copy, if there is one. */
async function pull() {
  const v = view();
  const sha = await head(v, "pc");
  if (!sha) throw new Said("Ο υπολογιστής δεν έχει στείλει ακόμα αντίγραφο.");
  if (sha === taken) return "same";
  const r = await github(v, "GET", `/contents/data.bin?ref=${sha}`, null, "application/vnd.github.raw+json");
  if (!r.ok) throw new Said("Το GitHub δεν απάντησε. Ξαναδοκιμάζω μόνο μου.");
  const blob = new Uint8Array(await r.arrayBuffer());
  return line(async () => {
    const d = JSON.parse(fn("do")("adopt", blob));
    if (d.error) throw new Said(d.error);
    taken = d.ok === "over" ? null : sha;
    if (d.ok !== "same") await keep();
    return d.ok;
  });
}

let sent = null; // the last entry the repository has

/** What was written here, for the computer to find. */
async function push(always) {
  const [v, blob] = await line(() => [view(), fn("phone").outgoing().toJs()]);
  const mark = `${v.device}:${v.n}:${v.base}`;
  if (mark === sent && !always) return;
  const branch = `phone-${v.device}`;
  const there = await head(v, branch);
  const made = async (path, body) => {
    const r = await github(v, "POST", path, body);
    if (!r.ok) throw new Said("Το GitHub δεν δέχτηκε την αποστολή. Ξαναδοκιμάζω μόνο μου.");
    return (await r.json()).sha;
  };
  const file = await made("/git/blobs", { content: base64(blob), encoding: "base64" });
  const tree = await made("/git/trees", { tree: [{ path: "data.bin", mode: "100644", type: "blob", sha: file }] });
  const who = { name: "GoldSeeker", email: "goldseeker@goldseeker.invalid", date: new Date().toISOString() };
  const commit = await made("/git/commits", { message: "data", tree, parents: [], author: who, committer: who });
  const r = there
    ? await github(v, "PATCH", `/git/refs/heads/${branch}`, { sha: commit, force: true })
    : await github(v, "POST", "/git/refs", { ref: `refs/heads/${branch}`, sha: commit });
  if (!r.ok) throw new Said("Το GitHub δεν δέχτηκε την αποστολή. Ξαναδοκιμάζω μόνο μου.");
  sent = mark;
}

// ---- one thing at a time

let last = Promise.resolve();
function line(act) {
  const mine = last.then(act);
  last = mine.catch(() => undefined);
  return mine;
}

const view = () => JSON.parse(fn("view")());
const shown = () => ({ ...view(), token: undefined }); // the page never needs the key

/** What the program itself wants done in the second engine. */
const wants = () => {
  const jobs = fn("heavy").toJs();
  fn("heavy").clear();
  if (jobs.length) postMessage({ heavy: jobs });
};

const ops = {
  call: ({ method, path, query, headers, body }) =>
    line(async () => {
      const answer = await fn("call")(method, path, query, headers, body ?? null);
      const [status, given, bytes, changed] = answer;
      if (method !== "GET") await keep(); // it says «saved» only when it is
      wants();
      return { status, headers: given, body: bytes, changed };
    }),
  view: () => line(shown),
  do: ({ what, value }) =>
    line(async () => {
      const d = JSON.parse(fn("do")(what, value ?? null));
      if (d.error) throw new Said(d.error);
      taken = sent = null;
      await keep();
      return shown();
    }),
  pull,
  push: ({ always }) => push(always),
  tick: () =>
    line(async () => {
      fn("tick")();
      if (fn("dirty")()) await keep();
      wants();
    }),
  due: () => line(() => fn("due")()),
  copy: () => line(() => ({ files: filesNow(), upto: view().n, base: view().base })),
  take: ({ db, upto, base }) =>
    line(async () => {
      if (db) py.FS.writeFile("/data/scan.db", db);
      const ok = fn("take")(upto, db ? (base ?? "") : "failed");
      await keep();
      return ok;
    }),
};

let ready = null;

onmessage = async ({ data: m }) => {
  if (m.work) {
    for (const [key, module] of m.compiled ?? []) compiled.set(key, module);
    try {
      await engine(async () => m.files);
      fn("work")(JSON.stringify(m.work));
      const db = py.FS.readFile("/data/goldseeker.db");
      postMessage({ db }, [db.buffer]);
    } catch (e) {
      postMessage({ failed: String(e).slice(-2000) });
    }
    return;
  }
  if (m.open) {
    ready = engine(() => idb("readonly", (s) => s.get("data"))).then(async () => {
      const version = await fn("start")();
      await keep();
      postMessage({ opened: shown(), version });
      try {
        postMessage({ compiled });
      } catch {} // a browser that does not hand them over: the second engine compiles its own
    });
    ready.catch((e) => postMessage({ failed: String(e).slice(-2000) }));
    return;
  }
  try {
    await ready;
    const value = await ops[m.op](m);
    postMessage({ id: m.id, value });
  } catch (e) {
    if (!(e instanceof Said)) console.error(e);
    postMessage({ id: m.id, error: e instanceof Said ? e.message : "Κάτι δεν πήγε καλά στο κινητό. Δοκίμασε ξανά.", said: e instanceof Said });
  }
};
