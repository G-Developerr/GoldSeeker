import { type Browser, type BrowserContext, type BrowserContextOptions, type ConsoleMessage, expect, type Page } from "@playwright/test";

export const COMPUTER = "http://127.0.0.1:8797";
export const HOST = "http://127.0.0.1:8798";
export const PHONE = `${HOST}/GoldSeeker-iPhone`;
export const GITHUB_KEY = `github_pat_${"A1b2C3d4".repeat(6)}`; // made up, as in backend/tests/fake_github.py
export const PASSWORD = "Correct-Horse-9-Battery";

/** See `github`, `world` and `code` of backend/tests/phone_server.py. */
export const github = async (query = "") => (await (await fetch(`${HOST}/test/github${query}`)).json()) as { branches: string[] };
export const world = async (query = "") => (await (await fetch(`${HOST}/test/world${query}`)).json()) as { asked: string[] };
export const code = async () => (await fetch(`${HOST}/test/code`)).text();

export interface Sides {
  phone: BrowserContext;
  computer: BrowserContext;
  p: Page; // the phone
  c: Page; // the computer
  errors: string[];
}

export async function openBoth(browser: Browser, contextOptions: BrowserContextOptions): Promise<Sides> {
  // What the phone asks of the world is answered by backend/tests/phone_server.py.
  const phone = await browser.newContext({ ...contextOptions, proxy: { server: "http://127.0.0.1:8796", bypass: "127.0.0.1" }, ignoreHTTPSErrors: true });
  await phone.addInitScript(() => localStorage.setItem("goldseeker:nav-folded", "[]")); // every link of the menu is there
  const errors: string[] = [];
  const computer = await browser.newContext({ locale: "el-GR", timezoneId: "Europe/Athens", viewport: { width: 1280, height: 900 }, serviceWorkers: "block" });
  return { phone, computer, p: await newTab(phone, errors), c: await computer.newPage(), errors };
}

export async function newTab(phone: BrowserContext, errors: string[]): Promise<Page> {
  const p = await phone.newPage();
  // Safari's engine also writes down what others answer: a branch that GitHub does not have yet, a source that a test takes away.
  const others = (m: ConsoleMessage) => /net::ERR_/.test(m.text()) || (m.text().startsWith("Failed to load resource") && !m.location().url.startsWith(HOST));
  p.on("console", (m) => m.type() === "error" && !others(m) && errors.push(`${m.text()} ${m.location().url}`));
  p.on("pageerror", (e) => errors.push(e.message));
  return p;
}

/** Another page of the app without opening the program again. */
export async function visit(p: Page, href: string) {
  const path = `/GoldSeeker-iPhone${href === "/" ? "" : href}`;
  await p.evaluate((to) => {
    const a = document.querySelector<HTMLAnchorElement>(`a[href="${to}"]`);
    if (!a) throw new Error(`no link to ${to}`);
    a.click();
  }, path);
  await expect.poll(() => new URL(p.url()).pathname.replace(/\/$/, "")).toBe(path);
  await expect(p.locator("main h1").first()).toBeVisible();
}

export async function opens(p: Page) {
  await expect(p.locator("main h1").first()).toBeVisible({ timeout: 60_000 });
}

export async function openHere(p: Page, says?: string) {
  await p.goto(`${PHONE}/`);
  if (says) await expect(p.getByText(says)).toBeVisible();
  await p.getByRole("button", { name: "Άνοιγμα εδώ, χωρίς εγκατάσταση" }).click();
  await notLinked(p);
}

export async function notLinked(p: Page) {
  await expect(p.getByRole("heading", { name: "Σύνδεση με τον υπολογιστή σου" })).toBeVisible({ timeout: 60_000 });
}

export async function signIn(c: Page) {
  await c.goto(`${COMPUTER}/login`);
  await c.locator("input[name=username]").fill("owner");
  await c.locator("input[type=password]").fill(PASSWORD);
  await c.locator("button[type=submit]").click();
  await c.getByLabel("Κωδικός 2FA (6 ψηφία)").fill(await code());
  await c.locator("button[type=submit]").click();
  await expect(c.locator("main h1").first()).toBeVisible();
}

export const card = (c: Page) => c.locator("#phone");

/** Opens the link, or shows its code again. Without a key: the computer has it already. */
export async function linkCode(c: Page, key?: string): Promise<Buffer> {
  await expect(card(c).getByLabel("Κωδικός 2FA (6 ψηφία)")).toBeVisible();
  if (key) await card(c).getByLabel("Κλειδί του GitHub").fill(key);
  await card(c).getByLabel("Ο κωδικός σου στο GoldSeeker").fill(PASSWORD);
  await card(c).getByLabel("Κωδικός 2FA (6 ψηφία)").fill(await code());
  await card(c).getByRole("button", { name: /^(Άνοιγμα σύνδεσης|Δείξε τον κωδικό)$/ }).click();
  return photoOfCode(c);
}

export async function photoOfCode(c: Page): Promise<Buffer> {
  const qr = card(c).getByAltText("Κωδικός σύνδεσης για το κινητό");
  await qr.evaluate((i: HTMLImageElement) => i.decode()); // drawn, not only there
  const whole = (i: Element) => {
    const b = i.getBoundingClientRect();
    return [b.left + 9, b.right - 9].every((x) => [b.top + 9, b.bottom - 9].every((y) => document.elementFromPoint(x, y) === i));
  };
  await expect.poll(() => qr.evaluate(whole)).toBe(true); // on the screen, with nothing over it
  return qr.screenshot({ animations: "disabled" });
}

/** The code in front of the camera. The first pictures get lost, as they may on a phone that is short of memory. False where the browser has no camera to make up. */
export async function filmCode(p: Page, photo: Buffer): Promise<boolean> {
  const films = await p.evaluate(async (code) => {
    const canvas = document.createElement("canvas");
    const c = canvas.getContext("2d");
    if (!c || !canvas.captureStream || !navigator.mediaDevices) return false;
    const i = new Image();
    i.src = `data:image/png;base64,${code}`;
    await i.decode();
    [canvas.width, canvas.height] = [1280, 720];
    const draw = () => {
      c.fillStyle = "#666";
      c.fillRect(0, 0, 1280, 720);
      c.drawImage(i, 350, 70, 580, 580);
    };
    draw();
    window.setInterval(draw, 100);
    const film = canvas.captureStream(10);
    Object.assign(window, { film });
    MediaDevices.prototype.getUserMedia = async () => film; // on the object itself Safari's engine may forget it
    const read = CanvasRenderingContext2D.prototype.getImageData;
    let lost = 0;
    CanvasRenderingContext2D.prototype.getImageData = function (...a) {
      if (++lost <= 3) throw new DOMException("no picture", "InvalidStateError");
      return read.apply(this, a);
    };
    return true;
  }, photo.toString("base64"));
  if (films) {
    await p.getByRole("button", { name: "Σκάναρε τον κωδικό" }).click();
    await p.waitForFunction(() => (window as unknown as { film: MediaStream }).film.getTracks().every((t) => t.readyState === "ended")); // off again
  }
  return films;
}

export const scanCode = (p: Page, photo: Buffer) => p.locator("input[type=file]").setInputFiles({ name: "code.png", mimeType: "image/png", buffer: photo });

const NOW = { name: "Συγχρονισμός τώρα" };

export async function syncPhone(p: Page) {
  if (!new URL(p.url()).pathname.endsWith("/devices")) await visit(p, "/devices");
  await p.getByRole("button", NOW).click();
  await expect(p.getByRole("button", NOW)).toBeEnabled();
}

export async function syncComputer(c: Page) {
  await c.goto(`${COMPUTER}/devices`);
  await card(c).getByRole("button", NOW).click();
  await expect(card(c).getByRole("button", NOW)).toBeEnabled();
}

/** The first coin of the list gets a price at which the owner wants to be told. */
export async function priceAlert(p: Page, value: string) {
  await p.getByRole("button", { name: "Επεξεργασία" }).first().click();
  await p.getByLabel("Ειδοποίηση αν πέσει κάτω από (€)").fill(value);
  await p.getByRole("button", { name: "Αποθήκευση" }).click();
}

export async function closeLink(c: Page) {
  c.once("dialog", (d) => void d.accept());
  await c.goto(`${COMPUTER}/devices`);
  await card(c).getByRole("button", { name: "Κλείσιμο σύνδεσης" }).click();
  await expect(card(c)).toContainText("Κλειστή");
}
