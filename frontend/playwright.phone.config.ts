import { defineConfig, devices } from "@playwright/test";

// GoldSeeker by itself inside a phone, next to a computer it is joined with. Needs the desktop build in out/ and the
// phone's page (phone/build.py) in the folder GOLDSEEKER_PHONE_SITE. Made-up data, no network.
// GOLDSEEKER_E2E_WEBKIT=1: in Safari's engine, where it is installed.
const COMPUTER = 8797;
const PHONE = 8798;

// eslint-disable-next-line @typescript-eslint/no-unused-vars
const { defaultBrowserType, ...iphone } = devices["iPhone 15"];

export default defineConfig({
  testDir: "e2e-phone",
  timeout: 150_000,
  expect: { timeout: 20_000 },
  workers: 1,
  reporter: "list",
  use: { ...iphone, browserName: process.env.GOLDSEEKER_E2E_WEBKIT ? "webkit" : "chromium", locale: "el-GR", timezoneId: "Europe/Athens", trace: "off", screenshot: "only-on-failure" },
  webServer: {
    command: `${process.env.GOLDSEEKER_PYTHON ?? "python"} tests/phone_server.py ${COMPUTER} ${PHONE} ${process.env.GOLDSEEKER_PHONE_SITE}`,
    cwd: "../backend",
    url: `http://127.0.0.1:${COMPUTER}/api/health`,
    reuseExistingServer: !process.env.CI,
    timeout: 120_000,
  },
});
