import { defineConfig, devices } from "@playwright/test";

// The real app with a made-up market and owner (backend/tests/ui_server.py). Needs the desktop build in out/.
const PORT = 8799;

export default defineConfig({
  testDir: "e2e",
  timeout: 60_000,
  retries: process.env.CI ? 1 : 0,
  workers: 2,
  reporter: "list",
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    locale: "el-GR",
    timezoneId: "Europe/Athens",
    serviceWorkers: "block", // they would answer from their cache
    storageState: "e2e/.state/owner.json",
    trace: "off",
    screenshot: "only-on-failure",
  },
  projects: [
    { name: "sign-in", testMatch: "sign-in.setup.ts", use: { storageState: { cookies: [], origins: [] } } },
    { name: "computer", testMatch: "*.spec.ts", dependencies: ["sign-in"], use: { ...devices["Desktop Chrome"] } },
    { name: "android", testMatch: "screens.spec.ts", dependencies: ["sign-in"], use: { ...devices["Pixel 7"] } },
    // Safari's engine. Only where it is installed: npx playwright install webkit
    ...(process.env.GOLDSEEKER_E2E_WEBKIT ? [{ name: "iphone", testMatch: "screens.spec.ts", dependencies: ["sign-in"], use: { ...devices["iPhone 14"] } }] : []),
  ],
  webServer: {
    command: `${process.env.GOLDSEEKER_PYTHON ?? "python"} tests/ui_server.py ${PORT}`,
    cwd: "../backend",
    url: `http://127.0.0.1:${PORT}/api/health`,
    reuseExistingServer: !process.env.CI,
    timeout: 120_000,
  },
});
