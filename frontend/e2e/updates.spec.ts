import { expect, test } from "@playwright/test";

const base = {
  current: "0.36.0", supported: true, can_install: true, in_app: false, coming: null, refused: null, just_in: null, checked_at: "2026-12-24T10:00:00+00:00", error: null, needs_key: false, has_key: false,
  new: { version: "0.37.0", size: 38_000_000, notes: ["Κάτι νέο"] }, work: { stage: "idle", done: 0, total: 0, error: null },
};

test("a newer version is offered on every page and goes in with one press", async ({ page }) => {
  let work: Record<string, unknown> = base.work;
  await page.route("**/api/updates", (r) => r.fulfill({ json: { ...base, work } }));
  await page.route("**/api/updates/install", (r) => {
    work = { stage: "downloading", done: 19_000_000, total: 38_000_000, error: null };
    return r.fulfill({ json: { ...base, work } });
  });
  await page.goto("/portfolio");
  await expect(page.getByText("Νέα έκδοση 0.37.0")).toBeVisible();
  const box = (await page.getByRole("region", { name: "Νέα έκδοση" }).boundingBox())!;
  const width = page.viewportSize()!.width;
  expect(box.x + box.width).toBeGreaterThan(width - 60); // at the right, under the header
  expect(box.y).toBeLessThan(120);
  await page.getByRole("button", { name: "Reload" }).click();
  await expect(page.getByText("Κατεβαίνει η νέα έκδοση…")).toBeVisible();
  work = { stage: "opening", done: 38_000_000, total: 38_000_000, error: null };
  await expect(page.getByText("θα ξανανοίξει μόνο του")).toBeVisible();
  work = { stage: "failed", done: 0, total: 0, error: "Το αρχείο δεν κατέβηκε σωστά" };
  await expect(page.getByText("Το αρχείο δεν κατέβηκε σωστά")).toBeVisible();
  await expect(page.getByRole("button", { name: "Reload" })).toBeEnabled();
});

test("the parts go in while the page stays, and the new version shows on the same page", async ({ page }) => {
  let work: Record<string, unknown> = base.work;
  let current = "0.36.0";
  let loads = 0;
  page.on("load", () => loads++);
  const inside = () => ({ ...base, in_app: true, current, new: current === "0.36.0" ? base.new : null, work });
  await page.route("**/api/updates", (r) => r.fulfill({ json: inside() }));
  await page.route("**/api/updates/install", (r) => {
    work = { stage: "checking", done: 1, total: 1, error: null };
    return r.fulfill({ json: inside() });
  });
  let health = 200;
  await page.route("**/api/health", (r) => (health === 200 ? r.fulfill({ json: { version: current, database: "ok" } }) : r.abort()));
  await page.goto("/portfolio");
  await expect(page.getByText("χωρίς να κλείσει τίποτα")).toBeVisible();
  await page.getByRole("button", { name: "Reload" }).click();
  await expect(page.getByText("Δοκιμάζω τη νέα έκδοση στην άκρη")).toBeVisible();
  work = { stage: "restarting", done: 1, total: 1, error: null };
  await expect(page.getByText("Μην κλείσεις κάτι")).toBeVisible();
  health = 0; // the engine changes over
  await page.route("**/api/updates", (r) => (health ? r.fulfill({ json: inside() }) : r.abort()));
  await page.waitForTimeout(3000);
  await expect(page.getByText("Μην κλείσεις κάτι")).toBeVisible();
  expect(loads).toBe(1);
  current = "0.37.0";
  work = base.work;
  health = 200;
  await expect(page.getByText("Μην κλείσεις κάτι")).toBeHidden();
  await expect.poll(() => loads).toBe(2);
  await expect(page).toHaveURL(/portfolio/);
  await expect(page.getByRole("region", { name: "Νέα έκδοση" })).toBeHidden();
  await page.waitForTimeout(2500);
  expect(loads).toBe(2); // once
});

test("a page that was open somewhere else asks before it loads again", async ({ page }) => {
  let current = "0.36.0";
  await page.route("**/api/updates", (r) => r.fulfill({ json: { ...base, new: null, current } }));
  await page.clock.install();
  await page.goto("/portfolio");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  current = "0.37.0";
  await page.clock.runFor(61_000);
  await expect(page.getByText("Μπήκε νέα έκδοση")).toBeVisible();
  await page.getByRole("button", { name: "Reload" }).click();
  await expect(page.getByText("Μπήκε νέα έκδοση")).toBeHidden();
});

test("a version that did not open says so once", async ({ page }) => {
  const back = { ...base, new: null, refused: "0.37.0", error: "Η 0.37.0 δεν άνοιξε σωστά και γύρισα σε αυτήν που έχεις." };
  await page.route("**/api/updates", (r) => r.fulfill({ json: back }));
  await page.goto("/portfolio");
  await expect(page.getByText("Έμεινες στην 0.36.0")).toBeVisible();
  await expect(page.getByRole("button", { name: "Reload" })).toBeHidden();
  await page.getByRole("button", { name: "Εντάξει" }).click();
  await expect(page.getByText("Έμεινες στην 0.36.0")).toBeHidden();
});

test("after an update the page says once what changed", async ({ page }) => {
  await page.route("**/api/updates", (r) => r.fulfill({ json: { ...base, current: "0.37.1", new: null, just_in: { version: "0.37.1", notes: ["Κάτι νέο"] } } }));
  await page.goto("/portfolio");
  await expect(page.getByText("Ενημερώθηκε στην 0.37.1")).toBeVisible();
  await expect(page.getByText("Κάτι νέο")).toBeVisible();
  await page.getByRole("button", { name: "Εντάξει" }).click();
  await expect(page.getByText("Ενημερώθηκε στην 0.37.1")).toBeHidden();
  await page.reload();
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await page.waitForTimeout(1000);
  await expect(page.getByText("Ενημερώθηκε στην 0.37.1")).toBeHidden();
});

test("while the versions are private, the page asks for the key and explains it", async ({ page }) => {
  let sent = "";
  const closed = { ...base, new: null, needs_key: true, error: "Οι νέες εκδόσεις είναι σε ιδιωτικό χώρο." };
  await page.route("**/api/updates", (r) => r.fulfill({ json: closed }));
  await page.route("**/api/updates/key", (r) => {
    sent = r.request().postDataJSON().token;
    return r.fulfill({ json: { ...base, has_key: true } });
  });
  await page.goto("/portfolio");
  await page.getByRole("link", { name: "Βάλε κλειδί" }).click();
  await expect(page.getByText("Read-only")).toBeVisible();
  await page.getByLabel(/Κλειδί ανάγνωσης/).fill("github_pat_" + "a".repeat(40));
  await page.unroute("**/api/updates");
  await page.route("**/api/updates", (r) => r.fulfill({ json: { ...base, has_key: true } }));
  await page.getByRole("button", { name: "Αποθήκευση κλειδιού" }).click();
  await expect(page.getByRole("button", { name: "Ενημέρωση στην 0.37.0" })).toBeVisible();
  expect(sent).toMatch(/^github_pat_a+$/);
});

test("the menu says whether this is the newest version, and which one is on its way", async ({ page }) => {
  let state: Record<string, unknown> = { ...base, new: null, coming: "0.37.0" };
  await page.route("**/api/updates", (r) => r.fulfill({ json: state }));
  const menu = async () => {
    await page.goto("/portfolio");
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    const button = page.getByRole("button", { name: /μενού/i }).first();
    if (await button.isVisible()) await button.click();
  };
  await menu();
  await expect(page.getByRole("link", { name: "Έχεις την τελευταία ✓ Η 0.37.0 δοκιμάζεται, έρχεται" })).toBeVisible();
  state = base;
  await menu();
  await expect(page.getByRole("link", { name: "Βγήκε η 0.37.0" })).toBeVisible();
  state = { ...base, new: null, error: "Το GitHub δεν απάντησε." };
  await menu();
  await page.getByRole("link", { name: "Δεν ξέρω αν υπάρχει νεότερη" }).click();
  await expect(page).toHaveURL(/health/);
});
