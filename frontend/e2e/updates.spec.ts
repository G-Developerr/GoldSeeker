import { expect, test } from "@playwright/test";

const base = {
  current: "0.36.0", supported: true, can_install: true, checked_at: "2026-12-24T10:00:00+00:00", error: null, needs_key: false, has_key: false,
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
