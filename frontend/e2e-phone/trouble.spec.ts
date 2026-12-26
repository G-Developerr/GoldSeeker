import { type Browser, expect, type Page, test } from "@playwright/test";
import {
  card, closeLink, COMPUTER, github, GITHUB_KEY, HOST, linkCode, newTab, notLinked, openBoth, openHere, opens, PHONE, priceAlert, scanCode,
  type Sides, signIn, syncComputer, syncPhone, visit, world,
} from "./sides";

// What may go wrong between a phone and a computer. The computer never loses anything, and the owner is told.

let s: Sides;
let p: Page; // the phone
let c: Page; // the computer

test.describe.configure({ mode: "serial" });

test.beforeAll(async ({ browser, contextOptions }: { browser: Browser; contextOptions: object }) => {
  s = await openBoth(browser, contextOptions);
  ({ p, c } = s);
  await openHere(p);
  await signIn(c);
  await c.goto(`${COMPUTER}/devices`);
});

test.afterAll(async () => {
  await world("?host=1&sources=1&wait=0&cut=0");
  await s.phone.close();
  await s.computer.close();
});

const waits = () => card(c).getByRole("region", { name: "Από το iPhone" });
const main = () => p.locator("main");

test("a copy that did not come whole is not taken, and comes again", async () => {
  await world("?cut=1");
  await scanCode(p, await linkCode(c, GITHUB_KEY));
  await expect(p.getByText("Το αντίγραφο δεν κατέβηκε ολόκληρο")).toBeVisible({ timeout: 30_000 });
  await world("?cut=0");
  await p.getByRole("button", { name: "Δοκίμασε ξανά" }).click();
  await opens(p);
  await visit(p, "/portfolio");
  await expect(main()).toContainText("SOL");
});

test("what GitHub does not have any more goes up again", async () => {
  await expect.poll(async () => (await github()).branches.filter((b) => b.startsWith("phone-")).length).toBe(1);
  await github("?lose=1");
  await visit(p, "/watchlist");
  await priceAlert(p, "21,25");
  await expect(main()).toContainText("21,25");
  await syncPhone(p);
  await syncComputer(c);
  await expect(waits()).toContainText("ειδοποίηση κάτω από 21,25 €");
});

test("a yes counts for what was on the screen, and a no takes it off the phone too", async () => {
  await visit(p, "/watchlist");
  await priceAlert(p, "22,50");
  await expect(main()).toContainText("22,50");
  await syncPhone(p);
  const other = await s.computer.newPage(); // the newer one arrives while the first is on the screen
  await syncComputer(other);
  await expect(card(other)).toContainText("22,50");
  await other.close();
  await waits().getByRole("button", { name: "Ναι, πρόσθεσε" }).click();
  await expect(card(c)).toContainText("Άλλαξαν στο μεταξύ όσα ήρθαν από το κινητό");
  await expect(waits()).toContainText("2 αλλαγές από το iPhone");
  c.once("dialog", (d) => void d.accept());
  await waits().getByRole("button", { name: "Όχι" }).click();
  await expect(card(c)).toContainText("Εντάξει, δεν προστέθηκε τίποτα.");
  await expect(waits()).toHaveCount(0);
  await syncComputer(c);
  await syncPhone(p);
  await expect(p.getByText("Τίποτα δεν περιμένει.")).toBeVisible();
  await expect(p.getByLabel("Δεν μπήκε")).toHaveCount(2);
  await visit(p, "/watchlist");
  await expect(main()).not.toContainText("22,50");
});

async function buy(page: Page, eur: string) {
  const form = page.locator("main");
  await form.getByRole("combobox", { name: "Νόμισμα" }).first().selectOption("sol");
  await form.getByLabel("Πόσα νομίσματα").fill("0,4");
  await form.getByLabel("Πόσα € έδωσες συνολικά").fill(eur);
  await form.getByLabel("Χρέωση (€)").fill("0,10");
  await form.getByLabel("Ημερομηνία και ώρα (Ελλάδας): ώρα").selectOption("00");
  await form.getByLabel("Ημερομηνία και ώρα (Ελλάδας): λεπτά").selectOption("00");
  await form.getByRole("button", { name: "Καταχώριση" }).click();
  await expect(form).toContainText("Καταχωρίστηκε:");
}

test("a purchase that looks like one of the computer goes in only when the owner says that it is another one", async () => {
  await c.goto(`${COMPUTER}/portfolio`);
  await buy(c, "40");
  await visit(p, "/portfolio");
  await buy(p, "40,20");
  await syncPhone(p);
  await syncComputer(c);
  await expect(waits()).toContainText("Μοιάζει με αυτή που έχεις ήδη εδώ");
  await waits().getByLabel("Είναι άλλη κίνηση: πρόσθεσέ τη κι αυτή").check();
  await waits().getByRole("button", { name: "Ναι, πρόσθεσε" }).click();
  await expect(card(c)).toContainText("Προστέθηκαν: 1.");
  await syncComputer(c);
  await syncPhone(p);
  await expect(p.getByText("Τίποτα δεν περιμένει.")).toBeVisible();
});

type Coin = { coingecko_id: string; symbol: string; name: string };

test("a form that is open stays with its own coin when a new copy comes in", async () => {
  const [mine, other] = await c.evaluate(async () => {
    const get = async (path: string) => (await fetch(path)).json();
    const latest = await get("/api/research/cycles/latest");
    const have = ((await get("/api/watchlist")) as Coin[]).map((i) => i.coingecko_id);
    return ([...latest.candidates_list, ...latest.analysed_list] as Coin[]).filter((a) => !have.includes(a.coingecko_id));
  });
  const cardOf = (a: Coin) => main().locator("section, div").filter({ has: p.locator(`a[href*="id=${encodeURIComponent(a.coingecko_id)}"]`) }).filter({ hasText: "Τεχνικό σκορ ανά σάρωση" }).last();
  await visit(p, "/watchlist");
  await p.getByPlaceholder("π.χ. SOL ή Solana").fill(mine.name);
  await p.getByRole("button", { name: "Πρόσθεση" }).click();
  await cardOf(mine).getByRole("button", { name: "Επεξεργασία" }).click();
  await p.getByLabel("Ειδοποίηση αν πέσει κάτω από (€)").fill("1,11");
  const added = await c.evaluate(async (x) => (await fetch("/api/watchlist", {
    method: "POST", headers: { "content-type": "application/json", "x-goldseeker-csrf": "1" }, body: JSON.stringify({ coingecko_id: x.coingecko_id }),
  })).status, other);
  expect(added).toBeLessThan(300);
  await syncComputer(c);
  await p.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(cardOf(other)).toBeVisible({ timeout: 40_000 });
  await p.getByRole("button", { name: "Αποθήκευση" }).click();
  await expect(cardOf(mine)).toContainText("1,11");
  await expect(cardOf(other)).toContainText("Χωρίς ειδοποίηση τιμής");
  await syncPhone(p);
  await syncComputer(c);
  await waits().getByRole("button", { name: "Ναι, πρόσθεσε" }).click();
  await expect(card(c)).toContainText("Προστέθηκαν: 2.");
  await syncComputer(c);
  await syncPhone(p);
  await expect(p.getByText("Τίποτα δεν περιμένει.")).toBeVisible();
});

test("a paper comes down when it is opened, and then it stays", async () => {
  await c.goto(`${COMPUTER}/tax`);
  const paper = "Date,Coin,Quantity\n2026-01-02,SOL,0.4\n".repeat(400);
  await c.locator("main input[type=file]").setInputFiles({ name: "statement.csv", mimeType: "text/csv", buffer: Buffer.from(paper) });
  await expect(c.locator("main")).toContainText("statement.csv");
  await syncComputer(c);
  await syncPhone(p);
  await visit(p, "/tax");
  await expect(main()).toContainText("statement.csv");
  const take = async () => {
    const [file] = await Promise.all([p.waitForEvent("download"), main().getByText("Λήψη", { exact: true }).click()]);
    const parts: Buffer[] = [];
    for await (const part of await file.createReadStream()) parts.push(part as Buffer);
    return Buffer.concat(parts).toString();
  };
  await github("?down=1");
  const [why] = await Promise.all([p.waitForEvent("dialog"), main().getByText("Λήψη", { exact: true }).click()]);
  expect(why.message()).toBe("Τα αποδεικτικά είναι στον υπολογιστή σου. Για να ανοίξουν εδώ θέλουν ίντερνετ.");
  await why.accept();
  await github("?down=0");
  await visit(p, "/watchlist");
  await visit(p, "/tax");
  expect(await take()).toBe(paper);
  await github("?down=1");
  expect(await take()).toBe(paper);
  await github("?down=0");
});

test("a key of GitHub that is not valid any more is replaced on both sides, and what was written waits", async () => {
  const fresh = `github_pat_${"Z9y8X7w6".repeat(6)}`;
  await github(`?key=${fresh}`);
  await visit(p, "/watchlist");
  await priceAlert(p, "23,75");
  await expect(main()).toContainText("23,75");
  await expect(p.getByRole("alert").filter({ hasText: "Η σύνδεση με τον υπολογιστή θέλει ξανά τον κωδικό της" })).toBeVisible({ timeout: 30_000 });
  await visit(p, "/devices");
  await expect(main()).toContainText("Το GitHub δεν δέχεται πια το κλειδί της σύνδεσης");
  await syncComputer(c);
  const photo = await linkCode(c, fresh); // the field of the key is there without asking
  await scanCode(p, photo);
  await expect(main()).not.toContainText("Το GitHub δεν δέχεται πια το κλειδί", { timeout: 30_000 });
  await expect(p.locator("input[type=file]")).toHaveCount(0);
  await expect(main()).toContainText("ειδοποίηση κάτω από 23,75 €");
  await syncPhone(p);
  await syncComputer(c);
  await expect(waits()).toContainText("ειδοποίηση κάτω από 23,75 €");
  await waits().getByRole("button", { name: "Ναι, πρόσθεσε" }).click();
  await expect(card(c)).toContainText("Προστέθηκαν: 1.");
  await syncComputer(c);
});

test("what was not kept, because the storage went away for some seconds, is not there later and is not sent", async () => {
  await syncPhone(p);
  await expect(p.getByText("Τίποτα δεν περιμένει.")).toBeVisible();
  await visit(p, "/watchlist");
  const engine = p.workers().find((w) => w.url().endsWith("/engine/worker.js"));
  if (!engine) throw new Error("no engine");
  await engine.evaluate(() => {
    const real = IDBFactory.prototype.open;
    IDBFactory.prototype.open = () => {
      throw new DOMException("Connection to Indexed Database server lost. Refresh the page to try again", "UnknownError");
    };
    setTimeout(() => (IDBFactory.prototype.open = real), 13_000);
  });
  await priceAlert(p, "24,75");
  await expect(p.getByRole("alert").filter({ hasText: "Το κινητό δεν μπόρεσε να το κρατήσει" })).toBeVisible();
  await p.waitForTimeout(5_000); // the storage is back
  await syncPhone(p);
  await syncComputer(c);
  await expect(waits()).toHaveCount(0);
  await visit(p, "/watchlist");
  await expect(main()).toContainText("23,75");
  await expect(main()).not.toContainText("24,75");
  s.errors.splice(0, s.errors.length, ...s.errors.filter((e) => !e.includes("Indexed Database")));
});

test("without room nothing is said to be kept, and nothing of it is sent", async ({ browserName }) => {
  test.skip(browserName !== "chromium", "only Chromium lets a test take the room away");
  await syncPhone(p);
  await expect(p.getByText("Τίποτα δεν περιμένει.")).toBeVisible();
  const cdp = await s.phone.newCDPSession(p);
  await cdp.send("Storage.overrideQuotaForOrigin", { origin: HOST, quotaSize: 1000 });
  await visit(p, "/watchlist");
  await p.waitForTimeout(31_000); // for so long the browser remembers how much room there was
  await priceAlert(p, "24,25");
  await expect(p.getByRole("alert").filter({ hasText: "Το κινητό δεν έχει άλλο χώρο, οπότε αυτό δεν κρατήθηκε" })).toBeVisible();
  await p.getByRole("button", { name: "Ακύρωση" }).click();
  await visit(p, "/devices");
  await expect(main()).toContainText("Το κινητό δεν έχει άλλο χώρο");
  await expect(p.getByText("Τίποτα δεν περιμένει.")).toBeVisible();
  await syncPhone(p);
  await syncComputer(c);
  await expect(waits()).toHaveCount(0);
  await p.reload(); // it opens all the same
  await opens(p);
  await visit(p, "/watchlist");
  await expect(main()).toContainText("23,75");
  await expect(main()).not.toContainText("24,25");
  await cdp.send("Storage.overrideQuotaForOrigin", { origin: HOST });
  await priceAlert(p, "25,50");
  await expect(main()).toContainText("25,50");
  await visit(p, "/devices");
  await expect(main()).not.toContainText("Το κινητό δεν έχει άλλο χώρο");
  await expect(main()).toContainText("ειδοποίηση κάτω από 25,50 €");
});

test("only the tab that opened last works", async () => {
  await syncPhone(p);
  const second = await newTab(s.phone, s.errors);
  await second.goto(`${PHONE}/watchlist`);
  await opens(second);
  await expect(p.getByText("Το GoldSeeker άνοιξε και σε άλλη καρτέλα")).toBeVisible();
  await priceAlert(second, "26,25");
  await expect(second.locator("main")).toContainText("26,25");
  await p.getByRole("button", { name: "Χρήση εδώ" }).click();
  await opens(p);
  await expect(second.getByText("Το GoldSeeker άνοιξε και σε άλλη καρτέλα")).toBeVisible();
  await second.close();
  await visit(p, "/watchlist");
  await expect(main()).toContainText("26,25"); // what the other one wrote
});

test("the engine reaches only the addresses that it needs", async () => {
  await world();
  const engine = p.workers().find((w) => w.url().endsWith("/engine/worker.js"));
  if (!engine) throw new Error("no engine");
  const tried = await engine.evaluate(async () => {
    const far = "https://somewhere.example/taken?x=1";
    const out: string[] = [];
    await fetch(far, { mode: "no-cors" }).then(() => out.push("fetch"), () => undefined);
    try {
      const x = new XMLHttpRequest();
      x.open("GET", far, false);
      x.send();
      out.push("request");
    } catch {}
    return out;
  });
  expect(tried).toEqual([]);
  expect((await world()).asked).not.toContain("somewhere.example");
  s.errors.splice(0, s.errors.length, ...s.errors.filter((e) => !e.includes("somewhere.example"))); // the refusals that this test asked for
});

const search = () => p.getByRole("button", { name: "Έρευνα τώρα" });

test("a look at the market that finds no source changes nothing, and says so", async () => {
  await world("?sources=0");
  await visit(p, "/devices");
  await search().click();
  await expect(p.getByText("Η τελευταία έρευνα δεν τελείωσε εδώ")).toBeVisible({ timeout: 110_000 });
  await visit(p, "/opportunities");
  await expect(main()).toContainText("SOL");
  await world("?sources=1");
});

test("a newer copy of the computer wins over a look at the market that still runs", async () => {
  await visit(p, "/devices");
  await search().click();
  await expect(p.getByRole("button", { name: "Ψάχνω την αγορά…" })).toBeVisible();
  await c.goto(`${COMPUTER}/watchlist`);
  await priceAlert(c, "27,75");
  await expect(c.getByRole("button", { name: "Αποθήκευση" })).toHaveCount(0);
  await syncComputer(c);
  await p.getByRole("button", { name: "Συγχρονισμός τώρα" }).click();
  await expect(p.getByText("Όσο έτρεχε η έρευνα, ήρθε νεότερο αντίγραφο")).toBeVisible({ timeout: 110_000 });
  await expect(main()).toContainText("Δεν ταιριάζει με ό,τι έχει τώρα ο υπολογιστής"); // the same alert was changed on both
  await visit(p, "/watchlist");
  await expect(main()).toContainText("27,75");
  await expect(main()).not.toContainText("26,25");
});

test("sources that do not answer do not hold the pages for long", async () => {
  await world("?wait=30");
  await p.reload();
  await opens(p);
  const slow: string[] = [];
  const until = Date.now() + 75_000; // the once-a-minute look is inside
  for (let i = 0; Date.now() < until; i++) {
    const href = i % 2 ? "/portfolio" : "/watchlist";
    const from = Date.now();
    await visit(p, href);
    await expect(p.locator("main .animate-spin")).toHaveCount(0, { timeout: 100_000 });
    const took = Date.now() - from;
    if (took > 12_000) slow.push(`${href}: ${took} ms`);
    await p.waitForTimeout(3000);
  }
  await world("?wait=0");
  expect(slow).toEqual([]);
});

test("a phone with an old link is emptied, even when the computer has a new one", async () => {
  await visit(p, "/portfolio");
  await closeLink(c);
  await linkCode(c, `github_pat_${"Z9y8X7w6".repeat(6)}`);
  await p.goto(`${PHONE}/portfolio`);
  await notLinked(p);
  await expect(p.getByText("Η σύνδεση έκλεισε από τον υπολογιστή")).toBeVisible();
  const left = await p.evaluate(() => new Promise<number>((ok, no) => {
    const r = indexedDB.open("goldseeker");
    r.onerror = () => no(r.error);
    r.onsuccess = () => {
      const files = r.result.transaction("files").objectStore("files").get("data");
      files.onsuccess = () => ok(new TextDecoder().decode((files.result as Record<string, Uint8Array>)["phone.json"]).length);
    };
  }));
  expect(left).toBeLessThan(200); // no key, no name of a repository
  await p.goto(`${PHONE}/login`); // there is nothing to sign in to
  await notLinked(p);
  expect(new URL(p.url()).pathname).toBe("/GoldSeeker-iPhone/");
  await closeLink(c);
  expect(s.errors).toEqual([]);
});
