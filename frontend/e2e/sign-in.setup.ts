import { expect, test } from "@playwright/test";

test("a wrong password is refused, the right one opens the app", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveURL(/\/login/);
  await page.locator("input[name=username]").fill("owner");
  await page.locator("input[type=password]").fill("not-the-password");
  await page.locator("button[type=submit]").click();
  await expect(page.getByText("Λάθος όνομα χρήστη ή κωδικός")).toBeVisible();
  await page.locator("input[type=password]").fill("Correct-Horse-9-Battery");
  await page.locator("button[type=submit]").click();
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(page).not.toHaveURL(/login/);
  await page.context().storageState({ path: "e2e/.state/owner.json" });
});
