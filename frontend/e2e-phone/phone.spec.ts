import { type Browser, expect, type Page, test } from "@playwright/test";
import { NAV } from "../src/components/nav";
import {
  card, closeLink, code, COMPUTER, filmCode, github, GITHUB_KEY, notLinked, openBoth, openHere, opens, PASSWORD, photoOfCode, priceAlert, scanCode, type Sides, signIn, syncComputer,
  syncPhone, visit, world,
} from "./sides";

let s: Sides;
let p: Page; // the phone
let c: Page; // the computer

test.describe.configure({ mode: "serial" });

test.beforeAll(async ({ browser, contextOptions }: { browser: Browser; contextOptions: object }) => {
  s = await openBoth(browser, contextOptions);
  ({ p, c } = s);
});

test.afterAll(async () => {
  await s.phone.close();
  await s.computer.close();
});

test("in Safari it says how to install it, then the whole program comes down and opens", async () => {
  await openHere(p, "Προσθήκη στην οθόνη Αφετηρίας");
});

test("the computer opens the link and shows the code only after the password and 2FA", async () => {
  await signIn(c);
  await c.goto(`${COMPUTER}/devices`);
  await expect(card(c)).toContainText("Κλειστή");
  await card(c).getByLabel("Κλειδί του GitHub").fill(GITHUB_KEY);
  await card(c).getByLabel("Ο κωδικός σου στο GoldSeeker").fill("not-the-password");
  await card(c).getByLabel("Κωδικός 2FA (6 ψηφία)").fill(await code());
  await card(c).getByRole("button", { name: "Άνοιγμα σύνδεσης" }).click();
  await expect(card(c).getByRole("alert")).toContainText("Λάθος κωδικός πρόσβασης");
  await expect(card(c).getByAltText("Κωδικός σύνδεσης για το κινητό")).toHaveCount(0);
  const password = card(c).getByLabel("Ο κωδικός σου στο GoldSeeker");
  await password.fill("κωδικος");
  await expect(card(c).getByRole("status").filter({ hasText: "ελληνικά γράμματα" })).toBeVisible();
  await password.fill(PASSWORD);
  await expect(card(c).getByText("ελληνικά γράμματα")).toHaveCount(0);
  await expect(password).toHaveAttribute("type", "password");
  await card(c).getByRole("button", { name: "Δείξε τι γράφω" }).click();
  await expect(password).toHaveAttribute("type", "text");
  await card(c).getByRole("button", { name: "Δείξε τι γράφω" }).click();
  const digits = await code(); // as the authenticator shows them, with a gap
  await card(c).getByLabel("Κωδικός 2FA (6 ψηφία)").pressSequentially(`${digits.slice(0, 3)} ${digits.slice(3)}`);
  await expect(card(c).getByLabel("Κωδικός 2FA (6 ψηφία)")).toHaveValue(digits);
  await card(c).getByRole("button", { name: "Άνοιγμα σύνδεσης" }).click();
  await expect(card(c).getByAltText("Κωδικός σύνδεσης για το κινητό")).toBeVisible();
  expect((await github()).branches).toContain("pc");
});

test("the phone reads the code with its camera and has the computer's data", async () => {
  const photo = await photoOfCode(c);
  if (!(await filmCode(p, photo))) await scanCode(p, photo);
  await opens(p);
  await expect.poll(async () => (await github()).branches.filter((b) => b.startsWith("phone-")).length, { timeout: 30_000 }).toBe(1);
  await visit(p, "/portfolio");
  await expect(p.locator("main")).toContainText("SOL");
  await visit(p, "/finance");
  await expect(p.locator("main")).toContainText("Ενεργή έκδοση v1");
});

test("every page fits the phone and none fails", async () => {
  test.setTimeout(240_000);
  const wrong: string[] = [];
  for (const href of NAV.flatMap((g) => g.items.map((i) => i.href)).filter((h) => !["/security", "/health"].includes(h))) {
    await visit(p, href);
    await expect(p.locator("main .animate-spin"), href).toHaveCount(0);
    await p.waitForTimeout(250);
    const over = await p.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    if (over > 1) wrong.push(`${href} is ${over}px wider than the screen`);
    if (await p.getByText(/undefined|NaN|\[object Object\]|Invalid Date/).count()) wrong.push(`${href} shows a hole`);
    if (await p.locator("main").getByText(/Κάτι δεν πήγε καλά|Δεν φορτώθηκε|δεν απάντησε\. Κλείσε/).count()) wrong.push(`${href} says that something failed`);
  }
  expect(wrong).toEqual([]);
  expect(s.errors).toEqual([]);
});

test("what is written on the phone waits for the yes of the computer", async () => {
  await visit(p, "/watchlist");
  await priceAlert(p, "12,5");
  await expect(p.locator("main")).toContainText("12,5");
  await visit(p, "/devices");
  await expect(p.getByText("Τίποτα δεν περιμένει.")).toHaveCount(0);
  await syncPhone(p);
  await syncComputer(c);
  await expect(card(c)).toContainText("Να την προσθέσω;");
  await expect(card(c)).toContainText(/Λίστα παρακολούθησης, \S+.*: ειδοποίηση κάτω από 12,50 €/);
  await c.goto(`${COMPUTER}/watchlist`);
  await expect(c.locator("main h1")).toBeVisible();
  await expect(c.locator("main")).not.toContainText("12,5"); // nothing changed yet
  await c.goto(`${COMPUTER}/`);
  await c.getByRole("link", { name: /Από το κινητό/ }).click();
  await card(c).getByRole("button", { name: "Ναι, πρόσθεσε" }).click();
  await expect(card(c)).toContainText("Προστέθηκαν: 1.");
  await c.goto(`${COMPUTER}/watchlist`);
  await expect(c.locator("main")).toContainText("12,5");
  await c.goto(`${COMPUTER}/security`);
  await expect(c.locator("main")).toContainText("πριν από αλλαγές του κινητού"); // the backup came first
});

test("the answer of the computer comes back, and what changed there is seen here", async () => {
  await c.goto(`${COMPUTER}/watchlist`);
  await priceAlert(c, "11,75");
  await expect(c.getByRole("button", { name: "Αποθήκευση" })).toHaveCount(0);
  await syncComputer(c);
  await syncPhone(p);
  await expect(p.getByText("Τίποτα δεν περιμένει.")).toBeVisible();
  await expect(p.getByLabel("Μπήκε")).toHaveCount(1);
  await visit(p, "/watchlist");
  await expect(p.locator("main")).toContainText("11,75");
});

test("without internet it opens from the phone, with everything in it", async ({ browserName }) => {
  await visit(p, "/");
  expect(new URL(p.url()).pathname).toBe("/GoldSeeker-iPhone/"); // without the last slash it is outside the app
  await github("?down=1");
  await world("?host=0");
  // Playwright's WebKit cannot open a page offline, not even from the phone itself.
  if (browserName === "chromium") await s.phone.setOffline(true);
  await p.reload();
  await opens(p);
  await visit(p, "/watchlist");
  await expect(p.locator("main")).toContainText("11,75");
  await s.phone.setOffline(false);
  await world("?host=1");
  await github("?down=0");
});

test("the phone looks at the market by itself while its pages answer", async () => {
  await visit(p, "/devices");
  await p.getByRole("button", { name: "Έρευνα τώρα" }).click();
  await expect(p.getByRole("button", { name: "Ψάχνω την αγορά…" })).toBeVisible();
  await visit(p, "/portfolio");
  await expect(p.locator("main")).toContainText("SOL");
  await visit(p, "/devices");
  await expect(p.getByRole("button", { name: "Έρευνα τώρα" })).toBeVisible({ timeout: 110_000 });
  await expect(p.getByText("Η τελευταία έρευνα δεν τελείωσε εδώ")).toHaveCount(0);
  await visit(p, "/opportunities");
  await expect(p.locator("main")).toContainText("SOL");
});

test("closing the link on the computer empties the phone", async () => {
  await closeLink(c);
  await visit(p, "/devices");
  await p.getByRole("button", { name: "Συγχρονισμός τώρα" }).click();
  await expect(p.getByText("Η σύνδεση έκλεισε από τον υπολογιστή")).toBeVisible();
  await p.reload();
  await notLinked(p);
});
