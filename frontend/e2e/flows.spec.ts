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

test("a ready question is one press away, also after others were asked", async ({ page }) => {
  await page.goto("/agent");
  const ideas = page.getByRole("button", { name: "Τι να ρωτήσω;" });
  const shut = page.getByRole("button", { name: "Κλείσε τις έτοιμες ερωτήσεις" });
  await expect(ideas.or(shut)).toBeVisible();
  if (await ideas.isVisible()) await ideas.click();
  await page.getByRole("group", { name: "Θέμα" }).getByRole("button", { name: "Να μάθω" }).click();
  await page.locator("#ideas").getByRole("button", { name: "Τι είναι το stop loss;" }).click();
  await expect(page.locator("main").getByText(/^Stop loss/i).last()).toBeVisible();
  await expect(ideas).toBeVisible(); // it closes by itself, so the answer has the room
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

test("networks and sectors show what grows, and what is unknown", async ({ page }) => {
  await page.goto("/ecosystems");
  const solana = page.locator("main li").filter({ hasText: "Solana" }).first();
  await expect(solana).toContainText("Μικραίνει");
  await expect(page.locator("main li").filter({ hasText: "Tron" })).toContainText("Λείπουν στοιχεία"); // never a trend from half the figures
  const first = page.locator("main li").filter({ hasText: "Ανέβηκαν" }).first();
  await expect(first).toContainText("Βασικά δίκτυα");
  await page.getByRole("button", { name: "30 ημέρες" }).click();
  await expect(first).toContainText("Oracles");
});

test("a wallet is watched by its public address, a key is refused", async ({ page }) => {
  await page.goto("/wallets");
  const address = page.getByLabel("Δημόσια διεύθυνση");
  const agree = page.getByRole("checkbox");
  const watch = page.getByRole("button", { name: "Παρακολούθηση", exact: true });
  await address.fill("ab".repeat(32));
  await expect(watch).toBeDisabled(); // not before the owner agrees
  await agree.check();
  await watch.click();
  await expect(page.getByRole("alert").filter({ hasText: "ιδιωτικό κλειδί" })).toBeVisible();
  await expect(address).toHaveValue("");

  await address.fill("0x" + "cd".repeat(20));
  await page.getByLabel("Όνομα (προαιρετικό)").fill("Κρύο");
  await watch.click();
  await expect(page.getByRole("heading", { name: "Κρύο" })).toBeVisible();
  await expect(page.locator("main")).toContainText("C01");
  await expect(page.locator("main")).toContainText("1 άγνωστο token που δεν μετρήθηκε");
  page.once("dialog", (d) => d.accept());
  await page.getByRole("button", { name: "Σβήσιμο: Κρύο" }).click();
  await expect(page.getByRole("heading", { name: "Κρύο" })).toHaveCount(0);
});

test("trades of Binance: both sides of a coin trade are shown and chosen together", async ({ page }) => {
  await page.goto("/portfolio");
  const csv = "Date(UTC),Pair,Side,Price,Executed,Amount,Fee\n2026-10-01 10:15:30,C05EUR,BUY,10,2C05,20EUR,0.02EUR\n2026-10-02 10:15:30,C05EUR,SELL,11,9C05,99EUR,0EUR\n";
  await page.locator("input[type=file]").setInputFiles({ name: "trades.csv", mimeType: "text/csv", buffer: Buffer.from(csv) });
  await expect(page.getByText("Νέα: 1")).toBeVisible();
  await expect(page.getByText("Θέλει προσοχή: 1")).toBeVisible(); // sells more than there is
  await expect(page.getByText("Binance", { exact: true }).last()).toBeVisible();
  await expect(page.getByRole("button", { name: "Εισαγωγή (1)" })).toBeEnabled();
});

test("the chart draws its reading aids when asked", async ({ page }) => {
  await page.goto("/asset?id=sol");
  await page.getByRole("button", { name: "Fibonacci" }).click();
  await expect(page.getByText(/Fibonacci: η μεγαλύτερη/)).toBeVisible();
  await page.getByRole("button", { name: "Όγκος ανά τιμή" }).click();
  await expect(page.getByText(/Οι περισσότερες συναλλαγές έγιναν γύρω/)).toBeVisible();
  await expect(page.locator("main")).toContainText("Funding ανά 8 ώρες: +0,041%");
});

test("the chart is one choice: each range is its own chart", async ({ page }) => {
  await page.goto("/asset?id=sol");
  const ranges = page.getByRole("group", { name: "Διάστημα" });
  await expect(ranges.getByRole("button", { name: "6 μήνες" })).toHaveAttribute("aria-pressed", "true");
  for (const [range, candle] of [["4 ώρες", "5 λεπτά"], ["1 ημέρα", "15 λεπτά"], ["1 εβδομάδα", "1 ώρα"], ["1 μήνας", "4 ώρες"], ["3 μήνες", "1 ημέρα"], ["1 χρόνος", "1 ημέρα"], ["Από την αρχή", "1 εβδομάδα"]]) {
    await ranges.getByRole("button", { name: range }).click();
    await expect(ranges.locator("[aria-pressed=true]")).toHaveCount(1);
    await expect(ranges.getByRole("button", { name: range })).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByText(`Κάθε κερί είναι ${candle}.`)).toBeVisible();
    await expect(page.locator("main [aria-busy]")).toHaveCount(0);
    await expect(page.locator('dl[aria-label="Στο διάστημα"]')).toContainText(/Μεταβολή[+-]?[\d,.]+%/);
  }
  await expect(page.getByText(/Οι τιμές ξεκινούν την εβδομάδα/)).toBeVisible();
  await page.reload(); // the choice stays, for every coin
  await expect(ranges.getByRole("button", { name: "Από την αρχή" })).toHaveAttribute("aria-pressed", "true");
});

test("the wheel over the chart scrolls the page", async ({ page }) => {
  await page.goto("/asset?id=sol");
  const canvas = page.locator("main canvas").first();
  await canvas.scrollIntoViewIfNeeded();
  const box = (await canvas.boundingBox())!;
  await page.mouse.move(box.x + 200, box.y + 120);
  const before = await page.evaluate(() => window.scrollY);
  await page.mouse.wheel(0, 300);
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(before + 100);
});

test("the menu stays in sight and scrolls by itself", async ({ page }) => {
  await page.goto("/asset?id=sol");
  await expect(page.locator("main canvas").first()).toBeVisible();
  const menu = page.locator("[data-menu-scroll]");
  await page.evaluate(() => window.scrollTo(0, 900));
  const box = (await page.locator("aside").boundingBox())!;
  expect([box.y, box.height]).toEqual([0, page.viewportSize()!.height]);
  await menu.hover();
  await page.mouse.wheel(0, 5000);
  await expect.poll(() => menu.evaluate((e) => e.scrollHeight - e.clientHeight - e.scrollTop)).toBeLessThan(2);
  expect(await menu.evaluate((e) => getComputedStyle(e, "::-webkit-scrollbar").width)).toBe("12px"); // its bar can be seen
  expect(await page.evaluate(() => window.scrollY)).toBe(900); // the page did not move
  await page.goto("/security"); // a page far down the list: shown in it at once
  await expect(menu.locator("[aria-current=page]")).toBeInViewport();
});

test("the first page has the owner's coins, money, market and account in one place", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator("main h1")).toHaveText("Ημερήσια Σύνοψη");
  await expect(page.getByRole("region", { name: "Τα πιο σημαντικά" })).toContainText("Ο λογαριασμός διαχειριστή δεν έχει 2FA");
  const mine = page.getByRole("region", { name: "Τα νομίσματά σου" });
  await expect(mine.getByRole("article", { name: "Sol", exact: true })).toContainText("Αγορασμένο"); // bought by the made-up owner
  await expect(mine.getByRole("article", { name: "Eth", exact: true })).toContainText("Το παρακολουθείς");
  for (const title of ["Τα χρήματά σου", "Η αγορά", "Ο λογαριασμός σου", "Το σύστημα"]) await expect(page.getByRole("heading", { name: title })).toBeVisible();
  await page.goto("/intelligence"); // the address in messages of earlier versions
  await expect(page.locator("main h1")).toHaveText("Ημερήσια Σύνοψη");
});

test("the digest shows the day in euro and its bar goes to every part", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("region", { name: "Τα πιο σημαντικά" })).toContainText("Τα χρήματά σου σε 24 ώρες");
  const glance = page.getByRole("region", { name: "Με μια ματιά" });
  await expect(glance.getByRole("link")).toHaveCount(8);
  const bar = page.getByRole("navigation", { name: "Μέρη της σύνοψης" });
  for (const name of ["Αγορά", "Χρήματα", "Νομίσματα", "Τι έρχεται", "Ειδήσεις", "Σύστημα"]) {
    await bar.getByRole("link", { name }).click();
    await expect(bar.getByRole("link", { name })).toHaveAttribute("aria-current", "location");
  }
  await expect(bar).toBeInViewport();
});

test("the digest answers which coin to enter, also when it is none", async ({ page }) => {
  await page.goto("/");
  const card = page.locator("#entry");
  await expect(card).toContainText("Σε ποιο να μπω;");
  await expect(card).toContainText(/Τώρα σε κανένα|Σε κανένα ακόμα|Πέρασαν όλους τους ελέγχους/);
  await expect(card.getByRole("link").nth(1)).toBeVisible();
});

test("the small x takes a line off the digest, and the notifications bring it back", async ({ page }) => {
  await page.goto("/");
  const top = page.getByRole("region", { name: "Τα πιο σημαντικά" });
  const x = top.getByRole("button", { name: /^Βγάλε από τη σύνοψη: / }).last();
  const said = (await x.getAttribute("aria-label"))!.replace("Βγάλε από τη σύνοψη: ", "");
  await x.click();
  await expect(top.getByText(said, { exact: true })).toHaveCount(0);
  await expect(page.getByRole("status").filter({ hasText: "Έφυγε" })).toBeVisible();
  const news = page.locator("#news");
  await news.getByRole("button", { name: "Βγάλε από τη σύνοψη: Άλλες ειδήσεις που αξίζουν" }).click();
  await expect(news).toHaveCount(0);
  await page.reload();
  await expect(top).toBeVisible();
  await expect(top.getByText(said, { exact: true })).toHaveCount(0);
  await expect(news).toHaveCount(0);
  await page.goto("/notifications#hidden");
  const list = page.locator("#hidden");
  await expect(list).toContainText(said);
  await list.getByRole("button", { name: "Επαναφορά όλων" }).click();
  await expect(list).toContainText("Τίποτα.");
  await page.goto("/");
  await expect(top.getByText(said, { exact: true })).toBeVisible();
  await expect(news).toBeVisible();
});

test("the bar at the top fits every width", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator("main h1")).toBeVisible();
  for (const width of [320, 390, 640, 768, 1024, 1280]) {
    await page.setViewportSize({ width, height: 800 });
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), { message: `at ${width}px` }).toBeLessThanOrEqual(0);
  }
});

test("the guard shows a stop for what was bought, and what a fall of Bitcoin would do", async ({ page }) => {
  await page.goto("/guard");
  await expect(page.locator("main article").filter({ hasText: "SOL" })).toContainText("Stop τώρα");
  await expect(page.getByText("Bitcoin -20%")).toBeVisible();
  await expect(page.locator("main")).toContainText("δεν είναι εντολή στην πλατφόρμα σου");
});

test("the pilot is switched off and on, and says that the money is virtual", async ({ page }) => {
  await page.goto("/paper");
  const pilot = page.getByRole("switch", { name: "Αυτόματος πιλότος" });
  await expect(pilot).toBeChecked();
  await pilot.click();
  await expect(pilot).not.toBeChecked();
  await page.reload();
  await expect(pilot).not.toBeChecked();
  await pilot.click();
  await expect(pilot).toBeChecked();
  await expect(page.locator("main")).toContainText("Μόνο εικονικά χρήματα");
});

test("the menu of the phone takes the keyboard in and gives it back", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 800 });
  await page.goto("/");
  const open = page.getByRole("button", { name: "Μενού" });
  await open.click();
  await expect(page.getByRole("dialog").getByRole("link").first()).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(open).toBeFocused();
});

test("a device that wants less motion gets none", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  for (const path of ["/", "/guard", "/paper"]) {
    await page.goto(path);
    await expect(page.locator("main h1")).toBeVisible();
    await expect.poll(() => page.evaluate(() => document.getAnimations().filter((a) => Number(a.effect?.getComputedTiming().duration) > 20).length), { message: path }).toBe(0);
  }
});

test("a sale is counted before it is made", async ({ page }) => {
  await page.goto("/portfolio");
  await page.getByRole("link", { name: "Αν το πουλήσεις →" }).filter({ visible: true }).first().click();
  await expect(page.getByRole("heading", { name: "Πριν πουλήσεις" })).toBeVisible();
  await page.getByRole("button", { name: "25%", exact: true }).click();
  await page.getByRole("button", { name: "Υπολόγισε" }).click();
  await expect(page.locator("main")).toContainText("Θα πάρεις περίπου");
  await expect(page.locator("main")).toContainText("Τι να ξέρεις πριν το κάνεις");
  await page.getByRole("button", { name: "Όλο", exact: true }).click(); // the answer leaves: the page has to survive that
  await expect(page.getByText("Θα πάρεις περίπου")).toHaveCount(0); // never next to another amount
  await expect(page.getByRole("heading", { name: "Πριν πουλήσεις" })).toBeVisible();
  await page.getByRole("navigation", { name: "Αγορά ή πώληση" }).getByRole("link", { name: "Αγορά" }).click();
  await expect(page.getByRole("heading", { name: "Πριν αγοράσεις" })).toBeVisible();
});

test("a time that has passed says which one it is, and offers the one that was meant", async ({ page }) => {
  await page.clock.setFixedTime(new Date("2026-12-25T09:58:00Z")); // 11:58 in Athens
  await page.goto("/notifications#reminders");
  await page.getByRole("button", { name: "Νέα υπενθύμιση" }).click();
  const form = page.locator("#reminders form");
  await expect(form.getByText("Telegram")).toHaveCount(0); // nothing leaves the app, so nothing about it
  await form.getByLabel("Τι να σου θυμίσω").fill("να δω την αγορά");
  await form.getByLabel("Πότε (ώρα Ελλάδας): ημέρα").fill("2026-12-25");
  await form.getByLabel("Πότε (ώρα Ελλάδας): ώρα").selectOption("00");
  await form.getByLabel("Πότε (ώρα Ελλάδας): λεπτά").selectOption("20");
  await expect(form).toContainText("Σήμερα στις 00:20, μετά τα μεσάνυχτα");
  await form.getByRole("button", { name: "Βάλε την υπενθύμιση" }).click();
  await expect(form).toContainText("έχει περάσει. Τώρα είναι 11:58");
  await form.getByRole("button", { name: "Εννοώ 12:20, το μεσημέρι" }).click();
  await expect(form).toContainText("Σήμερα στις 12:20, το μεσημέρι");
  await expect(form.getByRole("alert")).toHaveCount(0);
});

test("something new comes out in the corner of any page, and leaves when it was seen", async ({ page }) => {
  const item = { id: 990001, kind: "reminder", kind_el: "Υπενθυμίσεις", severity: "info", title: "Να δω τα stop μου", body: "", link: "/notifications#reminders", created_at: new Date().toISOString(), read: false, deliveries: {}, delivery_error: null };
  const other = (id: number, title: string, minutes: number) => ({ ...item, id, kind: "news", kind_el: "Κρίσιμες ειδήσεις", severity: "critical", title, created_at: new Date(Date.now() + minutes * 60_000).toISOString() });
  let fresh: unknown[] = [];
  await page.route("**/api/notifications/unread-count", (r) => r.fulfill({ json: { unread: fresh.length, scanning: false, fresh } }));
  await page.route("**/api/notifications/*/read", (r) => { fresh = []; return r.fulfill({ json: { ok: true } }); });
  const comes = (what: unknown[]) => { fresh = what; return page.evaluate(() => window.dispatchEvent(new Event("gs:notifications-changed"))); };
  await page.goto("/portfolio");
  await expect(page.locator("main h1")).toBeVisible();
  const box = page.getByRole("alert", { name: "Νέα ειδοποίηση" });
  await expect(box).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => localStorage.getItem("gs-notifications-told-at"))).not.toBeNull();
  await comes([item]);
  await expect(box).toContainText("Να δω τα stop μου");
  await comes([other(990002, "Χακάρισμα στο SOL", 1), item]);
  await expect(box).toContainText("Και άλλη μία νέα");
  const bell = page.locator("header a[aria-label='Ειδοποιήσεις']");
  await expect(bell).toHaveText("2");
  await expect(bell.locator("svg")).toHaveCount(1);
  await box.getByRole("button", { name: "Εντάξει" }).click();
  await expect(box).toHaveCount(0);
  // A copy of the computer brings its own numbers to the phone, and may bring something older than what was closed there.
  const late = other(12, "Χακάρισμα στο ETH", -10);
  await comes([late]);
  await expect(box).toContainText("Χακάρισμα στο ETH");
  await box.getByRole("button", { name: "Εντάξει" }).click();
  await expect(box).toHaveCount(0);
  fresh = [late];
  await page.reload();
  await expect(page.locator("main h1")).toBeVisible();
  await expect(box).toHaveCount(0);
});

test("a request goes from the chat, and says the truth when it could not leave", async ({ page }, info) => {
  await page.goto("/agent");
  const box = page.locator("main textarea, main form input").last();
  await box.fill(`στείλε αίτημα: θέλω μεγαλύτερα γράμματα στα γραφήματα ${info.project.name}`);
  await box.press("Enter");
  const main = page.locator("main");
  await expect(main).toContainText("Δεν έφυγε ακόμα");
  await expect(main).toContainText("Δεν στάλθηκε ακόμα");
  await expect(main.getByRole("link", { name: "Άνοιγμα στο GitHub" }).last()).toBeVisible();
  await box.fill("πόσο ζυγίζει ένας ελέφαντας");
  await box.press("Enter");
  await expect(main.getByRole("button", { name: "Στείλ' το στο Claude" }).last()).toBeVisible();
});

test("a reminder is said to the assistant, saved, moved and erased", async ({ page }, info) => {
  const words = `να δω τα stop μου ${info.project.name}`;
  await page.goto("/agent");
  const box = page.locator("main textarea, main form input").last();
  await box.fill(`θύμισέ μου αύριο το πρωί ${words}`);
  await box.press("Enter");
  await expect(page.getByLabel("Τι να σου θυμίσω")).toHaveValue(words);
  await page.getByRole("button", { name: "Βάλε την υπενθύμιση" }).click();
  await expect(page.getByText("Μπήκε για")).toBeVisible();

  await page.goto("/notifications#reminders");
  const row = page.locator("#reminders li").filter({ hasText: words });
  await expect(row).toContainText("09:00");
  await row.getByRole("button", { name: "Αλλαγή" }).click();
  const form = page.locator("#reminders li form");
  await form.getByLabel("Επανάληψη").selectOption("week");
  await form.getByRole("button", { name: "Αποθήκευση" }).click();
  await expect(row).toContainText("Κάθε εβδομάδα");
  await page.goto("/");
  await expect(page.locator("main")).toContainText(words);

  await page.goto("/notifications#reminders");
  page.once("dialog", (d) => d.accept());
  await row.getByRole("button", { name: "Διαγραφή" }).click();
  await expect(row).toHaveCount(0);
});

test("a coin that ran up offers a day of waiting", async ({ page }) => {
  await page.goto("/check?coin=runr");
  await page.getByRole("button", { name: "25 €", exact: true }).click();
  await page.getByRole("button", { name: "Έλεγξέ το" }).click();
  await page.getByRole("button", { name: "Περιμένω 24 ώρες" }).click();
  await expect(page.getByRole("heading", { name: "Περιμένεις πριν αποφασίσεις" })).toBeVisible();
  await expect(page.locator("main")).toContainText("όχι τρόπος να βρεις καλύτερη τιμή"); // no promise
  await page.getByRole("button", { name: "Σταματάω την αναμονή" }).click();
  await expect(page.getByRole("button", { name: "Περιμένω 24 ώρες" })).toBeVisible();
  await page.getByRole("button", { name: "Διαγραφή αναμονής RUNR" }).click();
  await expect(page.getByRole("heading", { name: "Οι αναμονές σου" })).toHaveCount(0);
});

test("a monthly plan is made, paused and erased", async ({ page }) => {
  await page.goto("/plan");
  await page.getByRole("button", { name: "Αποθήκευση πλάνου" }).click();
  await expect(page.getByText("Γράψε ένα ποσό σε ευρώ, π.χ. 50.")).toBeVisible();
  await page.getByLabel("Κάθε μήνα (€)").fill("60,50");
  await page.getByRole("button", { name: "Αποθήκευση πλάνου" }).click();
  await expect(page.locator("main")).toContainText("Πλάνο 60,50");
  await page.getByRole("button", { name: "Παύση" }).click();
  await expect(page.getByText("Σε παύση")).toBeVisible();
  page.once("dialog", (d) => d.accept());
  await page.getByRole("button", { name: "Διαγραφή" }).click();
  await expect(page.getByRole("heading", { name: "Φτιάξε το πλάνο σου" })).toBeVisible();
});

test("a paper goes in the folder, proves a purchase and leaves", async ({ page }) => {
  await page.goto("/tax");
  await page.getByLabel(/Πρόσθεσε αρχεία/).setInputFiles({ name: "απόδειξη.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4\n%made up\n%%EOF") });
  const row = page.locator("main li").filter({ hasText: "απόδειξη.pdf" });
  await row.getByRole("button", { name: "Όσες δεν έχουν χαρτί" }).click();
  await row.getByRole("button", { name: /^Αποθήκευση/ }).click();
  await expect(page.getByText("Όλες οι αγορές σου έχουν αποδεικτικό.")).toBeVisible();
  page.once("dialog", (d) => d.accept());
  await row.getByRole("button", { name: "Διαγραφή" }).click();
  await expect(row).toHaveCount(0);
});

test("the exchange is read, never ordered from", async ({ page }) => {
  await page.goto("/portfolio#revolut");
  const card = page.locator("#revolut");
  await card.getByRole("button", { name: "Ξεκίνα τη σύνδεση" }).click();
  await expect(card.getByLabel("Δημόσιο κλειδί")).toHaveValue(/BEGIN PUBLIC KEY/);
  await card.getByLabel(/API key/).fill("a".repeat(64));
  await card.getByRole("button", { name: "Σύνδεση" }).click();
  await expect(card.getByText("Συνδεδεμένο")).toBeVisible();
  await card.getByRole("button", { name: "Δες τι νέο υπάρχει" }).click();
  await expect(card.locator("tbody tr")).toHaveCount(2);
  await expect(card).toContainText("ADA");
  await expect(card).toContainText("δεν έδωσε τη χρέωση"); // said, not swallowed
  await card.getByRole("button", { name: "Άφησέ την έξω" }).click();
  await expect(card.locator("tbody tr")).toHaveCount(1);
  await expect(card.getByRole("button", { name: "Εισαγωγή (1)" })).toBeVisible();
  page.once("dialog", (d) => d.accept());
  await card.getByRole("button", { name: "Αποσύνδεση" }).click();
  await expect(card.getByRole("button", { name: "Ξεκίνα τη σύνδεση" })).toBeVisible();
});

test("the course of the portfolio is drawn and its stretches change", async ({ page }) => {
  // The made-up purchase is three days old, too young for a choice: a shorter stretch is added to the answer.
  await page.route("**/api/learning/portfolio-path*", async (route) => {
    const response = await route.fetch();
    const course = await response.json();
    const all = course.stretches.at(-1);
    await route.fulfill({ response, json: { ...course, stretches: [{ ...all, key: "7", since: course.points[1].day }, all] } });
  });
  await page.goto("/portfolio");
  const card = page.locator("section", { has: page.getByRole("heading", { name: "Η πορεία σου" }) });
  await expect(card.getByRole("img", { name: /Αξία του χαρτοφυλακίου/ })).toBeVisible();
  await expect(card.getByRole("button", { name: "Όλα" })).toHaveAttribute("aria-pressed", "true");
  await card.getByRole("button", { name: "7 μέρες" }).click();
  await expect(card.getByRole("button", { name: "7 μέρες" })).toHaveAttribute("aria-pressed", "true");
  await expect(card.getByText("Τις τελευταίες 7 ημέρες")).toBeVisible();
  await expect(card.getByText("Τι έφερε κάθε νόμισμα")).toBeVisible();
});

test("the map of the market opens the coin that is pressed", async ({ page }) => {
  await page.goto("/market");
  const card = page.locator("section", { has: page.getByRole("heading", { name: "Χάρτης αγοράς" }) });
  await expect(card.locator("a.tile").first()).toBeVisible();
  await card.getByRole("button", { name: "7 μέρες" }).click();
  await expect(card.getByRole("button", { name: "7 μέρες" })).toHaveAttribute("aria-pressed", "true");
  await card.locator("a.tile").first().click();
  await expect(page).toHaveURL(/\/asset\?id=/);
});

test("an address that leads nowhere speaks Greek and shows the way", async ({ page }) => {
  const r = await page.goto("/old-bookmark");
  expect(r?.status()).toBe(404);
  await expect(page.getByRole("heading", { name: /δεν υπάρχει αυτή η σελίδα/ })).toBeVisible();
  await page.getByRole("link", { name: "Ημερήσια Σύνοψη" }).click();
  await expect(page.locator("main h1").first()).toHaveText("Ημερήσια Σύνοψη");
});

test("a file of the wrong kind is refused, one that is dropped is read", async ({ page }) => {
  await page.goto("/tax");
  const box = page.locator("label", { hasText: "Πρόσθεσε αρχεία" });
  const drop = async (name: string, type: string) => {
    const files = await page.evaluateHandle(([n, t]) => {
      const d = new DataTransfer();
      d.items.add(new File(["%PDF-1.4\n%made up\n%%EOF"], n, { type: t }));
      return d;
    }, [name, type]);
    await box.dispatchEvent("drop", { dataTransfer: files });
  };
  await drop("photo.exe", "application/x-msdownload");
  await expect(page.getByText(/δεν ταιριάζει εδώ/)).toBeVisible();
  await drop("dropped.pdf", "application/pdf");
  await expect(page.locator("main li", { hasText: "dropped.pdf" })).toBeVisible();
  page.once("dialog", (d) => d.accept());
  await page.locator("main li", { hasText: "dropped.pdf" }).getByRole("button", { name: "Διαγραφή" }).click();
  await expect(page.locator("main li", { hasText: "dropped.pdf" })).toHaveCount(0);
});

test("a paper trade is never stopped by a fee to look up, and says when the rule waits", async ({ page }) => {
  await page.goto("/venues");
  await expect(page.getByText("Άγνωστες χρεώσεις")).toHaveCount(0);
  await expect(page.getByText("Από τη δημόσια σελίδα της πλατφόρμας", { exact: false }).first()).toBeVisible();
  await expect(page.getByText("Crypto.com App", { exact: true }).first()).toBeVisible();
  const rows = page.getByRole("table").last().getByRole("row");
  await expect(rows).toHaveCount(7); // the comparison comes by itself, with every platform
  await expect(rows.nth(1)).toContainText("Revolut X φθηνότερη");
  await page.getByLabel("Ποσό €").fill("1000");
  await expect(rows.last()).toContainText("29,80 €");

  await page.route("**/api/learning/paper/rule", (r) => r.fulfill({ json: { state: "below" } }));
  await page.goto("/paper");
  const buy = page.getByRole("button", { name: "Εικονική αγορά στην τωρινή τιμή" });
  const rule = page.getByRole("checkbox", { name: /Ακολούθησε τον κανόνα/ });
  await rule.check();
  await expect(page.getByText("Αυτή τη στιγμή ο κανόνας περιμένει.", { exact: false })).toBeVisible();
  await expect(buy).toBeDisabled();
  await page.getByRole("button", { name: "Δοκιμή χωρίς τον κανόνα" }).click();
  await expect(rule).not.toBeChecked();
  await expect(buy).toBeEnabled();
});
