import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { createServer, type Server, type ServerResponse } from "node:http";
import { extname, join } from "node:path";
import { expect, test } from "@playwright/test";

// The app from a host of its own, that can put out a second version slowly.
const SITE = process.env.GOLDSEEKER_PHONE_SITE ?? "";
const PORT = 8795;
const BASE = "/GoldSeeker-iPhone";
const TYPES: Record<string, string> = { ".html": "text/html; charset=utf-8", ".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css", ".json": "application/json", ".wasm": "application/wasm", ".webmanifest": "application/manifest+json", ".png": "image/png", ".svg": "image/svg+xml", ".txt": "text/plain", ".woff2": "font/woff2" };
const V1 = (/"version":\s*"([^"]+)"/.exec(readFileSync(join(SITE, "files.json"), "utf8")) ?? [])[1];

let mode: "v1" | "slow-file" | "slow-sw" = "v1";
const SLOW = 45_000; // ms
const waiting = new Set<ServerResponse>();

function serve(): Server {
  return createServer((q, r) => {
    let path = decodeURIComponent(new URL(q.url ?? "/", "http://x").pathname);
    if (!path.startsWith(BASE)) return void r.writeHead(404).end();
    path = path.slice(BASE.length).replace(/^\/+/, "");
    if (path === "" || path.endsWith("/")) path += "index.html";
    let body: Buffer;
    try {
      body = readFileSync(join(SITE, path));
    } catch {
      try {
        body = readFileSync(join(SITE, `${path}.html`));
        path += ".html";
      } catch {
        return void r.writeHead(404).end();
      }
    }
    let hold = 0;
    if (mode !== "v1") {
      const changed = Buffer.concat([readFileSync(join(SITE, "manifest.webmanifest")), Buffer.from("\n")]);
      if (path === "manifest.webmanifest") {
        body = changed;
        if (mode === "slow-file") hold = SLOW;
      }
      if (path === "sw.js") {
        body = Buffer.from(body.toString().replaceAll(V1, "0.46.0-aaaaaaaaaa"));
        if (mode === "slow-sw") hold = SLOW;
      }
      if (path === "files.json") {
        const j = JSON.parse(body.toString());
        j.version = "0.46.0-aaaaaaaaaa";
        const h = createHash("sha256").update(changed).digest("hex");
        j.files["manifest.webmanifest"] = { ...j.files["manifest.webmanifest"], size: changed.length, hash: h };
        body = Buffer.from(JSON.stringify(j));
      }
    }
    const send = () => {
      waiting.delete(r);
      r.writeHead(200, { "content-type": TYPES[extname(path)] ?? "application/octet-stream", "cache-control": "no-cache" }).end(body);
    };
    if (hold) {
      waiting.add(r);
      setTimeout(send, hold);
    } else send();
  });
}

let host: Server;
test.beforeAll(async () => {
  host = serve();
  await new Promise<void>((ok) => host.listen(PORT, "127.0.0.1", ok));
});
test.afterAll(async () => {
  host.closeAllConnections();
  await new Promise((ok) => host.close(ok));
});

for (const slow of ["one of its files", "its list"] as const)
  test(`the app opens at once also while a newer version comes in slowly: ${slow}`, async ({ browser, contextOptions }) => {
    mode = "v1";
    const ctx = await browser.newContext({ ...contextOptions, proxy: { server: "http://127.0.0.1:8796", bypass: "127.0.0.1" }, ignoreHTTPSErrors: true });
    const p = await ctx.newPage();
    const opened = p.getByRole("heading", { name: "Σύνδεση με τον υπολογιστή σου" });
    await p.goto(`http://127.0.0.1:${PORT}${BASE}/`);
    await p.getByRole("button", { name: "Άνοιγμα εδώ, χωρίς εγκατάσταση" }).click();
    await expect(opened).toBeVisible({ timeout: 60_000 });
    const time = async () => {
      const from = Date.now();
      await p.reload();
      await expect(opened).toBeVisible({ timeout: 60_000 });
      return Date.now() - from;
    };
    const before = await time();
    mode = slow === "its list" ? "slow-sw" : "slow-file";
    await p.evaluate(() => void navigator.serviceWorker.getRegistration().then((r) => r?.update()));
    await expect.poll(() => waiting.size, { timeout: 15_000 }).toBeGreaterThan(0); // it is on its way
    expect(await time()).toBeLessThan(before + 10_000);
    expect(waiting.size).toBeGreaterThan(0); // and it still was
    await ctx.close();
  });
