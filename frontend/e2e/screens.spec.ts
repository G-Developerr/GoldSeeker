import { expect, type Page, test } from "@playwright/test";
import { NAV } from "../src/components/nav";

const PAGES = [...NAV.flatMap((g) => g.items.map((i) => i.href)), "/agent", "/asset?id=sol", "/check?coin=sol", "/check?sell=SOL"];

/** What an owner would notice: something wider than the screen, or a control outside it. */
async function faults(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const wide = document.documentElement.clientWidth;
    const out: string[] = [];
    const over = document.documentElement.scrollWidth - wide;
    if (over > 1) out.push(`the page is ${over}px wider than the screen`);
    for (const e of document.querySelectorAll<HTMLElement>("main button, main a, main select, main input, main summary")) {
      const b = e.getBoundingClientRect();
      if (!b.width || getComputedStyle(e).visibility === "hidden") continue;
      let up = e.parentElement;
      while (up && !/auto|scroll/.test(getComputedStyle(up).overflowX)) up = up.parentElement;
      if (!up && (b.right > wide + 1 || b.left < -1)) out.push(`outside the screen: ${(e.innerText || e.tagName).slice(0, 40)}`);
    }
    return out;
  });
}

for (const path of PAGES) {
  test(`${path} opens whole and without errors`, async ({ page }) => {
    const errors: string[] = [];
    page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
    page.on("pageerror", (e) => errors.push(e.message));
    const failed: string[] = [];
    page.on("response", (r) => r.status() >= 500 && failed.push(`${r.status()} ${r.url()}`));

    await page.goto(path);
    await expect(page.locator("main h1").first()).toBeVisible();
    await expect(page.locator("main .animate-spin")).toHaveCount(0, { timeout: 15_000 });
    await page.waitForLoadState("networkidle");
    await expect(page.getByText(/undefined|NaN|\[object Object\]|Invalid Date/)).toHaveCount(0);
    expect(await faults(page)).toEqual([]);
    expect(failed).toEqual([]);
    expect(errors).toEqual([]);
  });
}
