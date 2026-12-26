import { type BrowserContext, expect, type Page, type Route, test } from "@playwright/test";
import { NAV } from "../src/components/nav";

const COMPUTER = "http://127.0.0.1:8797";
const HOST = "http://127.0.0.1:8798";
const PHONE = `${HOST}/GoldSeeker-iPhone`;
const GITHUB_KEY = `github_pat_${"A1b2C3d4".repeat(6)}`; // made up, as in backend/tests/fake_github.py

/** What the phone asks of the world is answered by backend/tests/phone_server.py. */
async function world(route: Route) {
  const r = route.request();
  const a = await fetch(`${HOST}/test/out`, {
    method: r.method(),
    headers: { "x-test-url": r.url(), authorization: r.headers().authorization ?? "" },
    body: (r.postDataBuffer() ?? undefined) as BodyInit | undefined,
  });
  await route.fulfill({ status: a.status, headers: Object.fromEntries(a.headers), body: Buffer.from(await a.arrayBuffer()) });
}

const github = async (query = "") => (await (await fetch(`${HOST}/test/github${query}`)).json()) as { branches: string[] };
const code = async () => (await fetch(`${HOST}/test/code`)).text();

let phone: BrowserContext;
let computer: BrowserContext;
let p: Page; // the phone
let c: Page; // the computer
const errors: string[] = [];

/** Another page of the app without opening the program again. */
async function visit(href: string) {
  await p.evaluate((to) => {
    const a = document.querySelector<HTMLAnchorElement>(`a[href="${to}"]`);
    if (!a) throw new Error(`no link to ${to}`);
    a.click();
  }, `/GoldSeeker-iPhone${href === "/" ? "" : href}`);
  await expect.poll(() => new URL(p.url()).pathname.replace(/\/$/, "")).toBe(`/GoldSeeker-iPhone${href === "/" ? "" : href}`);
  await expect(p.locator("main h1").first()).toBeVisible();
}

async function phoneOpens() {
  await expect(p.locator("main h1").first()).toBeVisible({ timeout: 60_000 });
}

test.describe.configure({ mode: "serial" });

test.beforeAll(async ({ browser, contextOptions }) => {
  phone = await browser.newContext(contextOptions);
  await phone.route((u) => u.hostname !== "127.0.0.1", world);
  await phone.addInitScript(() => localStorage.setItem("goldseeker:nav-folded", "[]")); // every link of the menu is there
  p = await phone.newPage();
  p.on("console", (m) => m.type() === "error" && !/net::ERR_/.test(m.text()) && errors.push(m.text()));
  p.on("pageerror", (e) => errors.push(e.message));
  computer = await browser.newContext({ locale: "el-GR", timezoneId: "Europe/Athens", viewport: { width: 1280, height: 900 }, serviceWorkers: "block" });
  c = await computer.newPage();
});

test.afterAll(async () => {
  await phone.close();
  await computer.close();
});

test("in Safari it says how to install it, then the whole program comes down and opens", async () => {
  await p.goto(`${PHONE}/`);
  await expect(p.getByText("Προσθήκη στην οθόνη Αφετηρίας")).toBeVisible();
  await p.getByRole("button", { name: "Άνοιγμα εδώ, χωρίς εγκατάσταση" }).click();
  await expect(p.getByRole("heading", { name: "Σύνδεση με τον υπολογιστή σου" })).toBeVisible({ timeout: 60_000 });
});

test("the computer opens the link and shows the code only after the password and 2FA", async () => {
  await c.goto(`${COMPUTER}/login`);
  await c.locator("input[name=username]").fill("owner");
  await c.locator("input[type=password]").fill("Correct-Horse-9-Battery");
  await c.locator("button[type=submit]").click();
  await c.getByLabel("Κωδικός 2FA (6 ψηφία)").fill(await code());
  await c.locator("button[type=submit]").click();
  await expect(c.locator("main h1").first()).toBeVisible();
  await c.goto(`${COMPUTER}/devices`);
  const card = c.locator("#phone");
  await expect(card).toContainText("Κλειστή");
  await card.getByLabel("Κλειδί του GitHub").fill(GITHUB_KEY);
  await card.getByLabel("Ο κωδικός σου στο GoldSeeker").fill("not-the-password");
  await card.getByLabel("Κωδικός 2FA (6 ψηφία)").fill(await code());
  await card.getByRole("button", { name: "Άνοιγμα σύνδεσης" }).click();
  await expect(card.getByRole("alert")).toBeVisible();
  await expect(card.getByAltText("Κωδικός σύνδεσης για το κινητό")).toHaveCount(0);
  await card.getByLabel("Ο κωδικός σου στο GoldSeeker").fill("Correct-Horse-9-Battery");
  await card.getByLabel("Κωδικός 2FA (6 ψηφία)").fill(await code());
  await card.getByRole("button", { name: "Άνοιγμα σύνδεσης" }).click();
  await expect(card.getByAltText("Κωδικός σύνδεσης για το κινητό")).toBeVisible();
  expect((await github()).branches).toContain("pc");
});

test("the phone reads the code and has the computer's data", async () => {
  const qr = c.locator("#phone").getByAltText("Κωδικός σύνδεσης για το κινητό");
  await qr.evaluate((i: HTMLImageElement) => i.decode()); // drawn, not only there
  const photo = await qr.screenshot({ animations: "disabled" });
  await p.locator("input[type=file]").setInputFiles({ name: "code.png", mimeType: "image/png", buffer: photo });
  await phoneOpens();
  await expect.poll(async () => (await github()).branches.filter((b) => b.startsWith("phone-")).length, { timeout: 30_000 }).toBe(1);
  await visit("/portfolio");
  await expect(p.locator("main")).toContainText("SOL");
  await visit("/finance");
  await expect(p.locator("main")).toContainText("Ενεργή έκδοση v1");
});

test("every page fits the phone and none fails", async () => {
  test.setTimeout(240_000);
  const wrong: string[] = [];
  for (const href of NAV.flatMap((g) => g.items.map((i) => i.href)).filter((h) => !["/security", "/health"].includes(h))) {
    await visit(href);
    await expect(p.locator("main .animate-spin"), href).toHaveCount(0);
    await p.waitForTimeout(250);
    const over = await p.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    if (over > 1) wrong.push(`${href} is ${over}px wider than the screen`);
    if (await p.getByText(/undefined|NaN|\[object Object\]|Invalid Date/).count()) wrong.push(`${href} shows a hole`);
    if (await p.locator("main").getByText(/Κάτι δεν πήγε καλά|Δεν φορτώθηκε|δεν απάντησε\. Κλείσε/).count()) wrong.push(`${href} says that something failed`);
  }
  expect(wrong).toEqual([]);
  expect(errors).toEqual([]);
});

test("what is written on the phone waits for the yes of the computer", async () => {
  await visit("/watchlist");
  await p.getByRole("button", { name: "Επεξεργασία" }).first().click();
  await p.getByLabel("Ειδοποίηση αν πέσει κάτω από (€)").fill("12,5");
  await p.getByRole("button", { name: "Αποθήκευση" }).click();
  await expect(p.locator("main")).toContainText("12,5");
  await visit("/devices");
  await expect(p.getByText("Τίποτα δεν περιμένει.")).toHaveCount(0);
  await p.getByRole("button", { name: "Συγχρονισμός τώρα" }).click();
  await expect(p.getByRole("button", { name: "Συγχρονισμός τώρα" })).toBeEnabled();

  await c.goto(`${COMPUTER}/devices`);
  await c.locator("#phone").getByRole("button", { name: "Συγχρονισμός τώρα" }).click();
  await expect(c.locator("#phone")).toContainText("Να την προσθέσω;");
  await expect(c.locator("#phone")).toContainText(/Λίστα παρακολούθησης, \S+.*: ειδοποίηση κάτω από 12,50 €/);
  await c.goto(`${COMPUTER}/watchlist`);
  await expect(c.locator("main h1")).toBeVisible();
  await expect(c.locator("main")).not.toContainText("12,5"); // nothing changed yet
  await c.goto(`${COMPUTER}/`);
  await c.getByRole("link", { name: /Από το κινητό/ }).click();
  await c.locator("#phone").getByRole("button", { name: "Ναι, πρόσθεσε" }).click();
  await expect(c.locator("#phone")).toContainText("Προστέθηκαν: 1.");
  await c.goto(`${COMPUTER}/watchlist`);
  await expect(c.locator("main")).toContainText("12,5");
  await c.goto(`${COMPUTER}/security`);
  await expect(c.locator("main")).toContainText("πριν από αλλαγές του κινητού"); // the backup came first
});

test("the answer of the computer comes back, and what changed there is seen here", async () => {
  await c.goto(`${COMPUTER}/watchlist`);
  await c.getByRole("button", { name: "Επεξεργασία" }).first().click();
  await c.getByLabel("Ειδοποίηση αν πέσει κάτω από (€)").fill("11,75");
  await c.getByRole("button", { name: "Αποθήκευση" }).click();
  await expect(c.getByRole("button", { name: "Αποθήκευση" })).toHaveCount(0);
  await c.goto(`${COMPUTER}/devices`);
  await c.locator("#phone").getByRole("button", { name: "Συγχρονισμός τώρα" }).click();
  await expect(c.locator("#phone").getByRole("button", { name: "Συγχρονισμός τώρα" })).toBeEnabled();
  await p.getByRole("button", { name: "Συγχρονισμός τώρα" }).click();
  await expect(p.getByText("Τίποτα δεν περιμένει.")).toBeVisible();
  await expect(p.getByLabel("Μπήκε")).toHaveCount(1);
  await visit("/watchlist");
  await expect(p.locator("main")).toContainText("11,75");
});

test("without internet it opens from the phone, with everything in it", async () => {
  await github("?down=1");
  await phone.setOffline(true);
  await p.reload();
  await phoneOpens();
  await visit("/watchlist");
  await expect(p.locator("main")).toContainText("11,75");
  await phone.setOffline(false);
  await github("?down=0");
});

test("the phone looks at the market by itself while its pages answer", async () => {
  await visit("/devices");
  await p.getByRole("button", { name: "Έρευνα τώρα" }).click();
  await expect(p.getByRole("button", { name: "Ψάχνω την αγορά…" })).toBeVisible();
  await visit("/portfolio");
  await expect(p.locator("main")).toContainText("SOL");
  await visit("/devices");
  await expect(p.getByRole("button", { name: "Έρευνα τώρα" })).toBeVisible({ timeout: 110_000 });
  await expect(p.getByText("Η τελευταία έρευνα δεν τελείωσε εδώ")).toHaveCount(0);
  await visit("/opportunities");
  await expect(p.locator("main")).toContainText("SOL");
});

test("closing the link on the computer empties the phone", async () => {
  c.once("dialog", (d) => d.accept());
  await c.goto(`${COMPUTER}/devices`);
  await c.locator("#phone").getByRole("button", { name: "Κλείσιμο σύνδεσης" }).click();
  await expect(c.locator("#phone")).toContainText("Κλειστή");
  await visit("/devices");
  await p.getByRole("button", { name: "Συγχρονισμός τώρα" }).click();
  await expect(p.getByText("Η σύνδεση έκλεισε από τον υπολογιστή")).toBeVisible();
  await p.reload();
  await expect(p.getByRole("heading", { name: "Σύνδεση με τον υπολογιστή σου" })).toBeVisible({ timeout: 60_000 });
});
