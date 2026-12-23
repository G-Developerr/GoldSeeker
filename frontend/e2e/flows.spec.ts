import { expect, test } from "@playwright/test";

test("a month of real expenses is written, compared and erased", async ({ page }) => {
  await page.goto("/expenses");
  const months = page.getByLabel("Μήνας");
  const third = await months.locator("option").nth(3).getAttribute("value");
  await months.selectOption(third);
  const list = page.locator("main li");
  const before = await list.count();

  await page.getByRole("button", { name: "Αποθήκευση" }).click();
  await expect(page.getByText("Γράψε τουλάχιστον ένα ποσό.")).toBeVisible();

  const amounts = page.locator("main input[inputmode=decimal]");
  await amounts.nth(0).fill("2000");
  await amounts.nth(1).fill("600");
  await page.getByRole("button", { name: "Αποθήκευση" }).click();
  await expect(page.getByText("Λείπουν ακόμα 1 ποσό").or(page.getByText("Λείπει ακόμα 1 ποσό"))).toBeVisible(); // not taken for zero
  await amounts.nth(2).fill("310,50");
  await page.getByRole("button", { name: "Αποθήκευση" }).click();
  await expect(list).toHaveCount(before + 1);
  await expect(list.last()).toContainText("910,50");
  await expect(list.last()).toContainText("110,50");
  await expect(page.getByText(/χειρότερα από το προφίλ|Ταιριάζει με το προφίλ/)).toBeVisible();

  page.once("dialog", (d) => d.accept());
  await page.getByRole("button", { name: "Σβήσιμο" }).click();
  await expect(list).toHaveCount(before);
});

test("the assistant answers from the app's own figures", async ({ page }) => {
  await page.goto("/agent");
  const box = page.locator("main textarea, main form input").last();
  await box.fill("πόσα ξόδεψα τον τελευταίο μήνα;");
  await box.press("Enter");
  await expect(page.locator("main").getByText(/βγήκαν 780,40/)).toBeVisible();
  await expect(page.locator("main").getByText(/βγήκαν 845/)).toBeVisible();
});

test("the check before a purchase shows the limit and its reasons", async ({ page }) => {
  await page.goto("/check?coin=sol");
  await page.getByRole("button", { name: "50 €", exact: true }).click();
  await page.getByRole("button", { name: "Έλεγξέ το" }).click();
  await expect(page.locator("main")).toContainText("Τι έγινε σε παρόμοιες περιπτώσεις");
  await expect(page.locator("main")).toContainText("717 περιπτώσεις"); // never a chance without its sample
});

test("a known breach of a project is on its page", async ({ page }) => {
  await page.goto("/asset?id=sol");
  await expect(page.locator("main")).toContainText("Bridge of the test");
  await expect(page.getByRole("heading", { name: "Τι έγινε σε παρόμοιες περιπτώσεις" })).toBeVisible();
});

test("a price alert is saved and stays after a reload", async ({ page }) => {
  await page.goto("/watchlist");
  await page.getByRole("button", { name: "Επεξεργασία" }).first().click();
  await page.getByLabel("Ειδοποίηση αν πέσει κάτω από (€)").fill("12,5");
  await page.getByRole("button", { name: "Αποθήκευση" }).click();
  await expect(page.getByRole("button", { name: "Αποθήκευση" })).toHaveCount(0);
  await page.reload();
  await expect(page.locator("main")).toContainText("12,5");
});

test("the menu finds a page by an everyday word", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator("main .animate-spin")).toHaveCount(0);
  await expect(async () => {
    await page.keyboard.press("Control+k");
    await expect(page.locator("input:focus")).toBeVisible({ timeout: 1000 });
  }).toPass();
  await page.keyboard.type("ξοδεψα");
  await expect(page.getByText("Έξοδα του μήνα").last()).toBeVisible();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/expenses/);
});
