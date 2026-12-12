import { defineConfig } from "@playwright/test";
const isolatedURL = 'http://localhost:13000';
if (process.env.BASE_URL !== isolatedURL || process.env.MUSICSTUDIO_API_TOKEN !== 'e2e-only-no-live-provider-keys') {
  throw new Error('Browser tests must run through the isolated Docker E2E app. Run scripts/verify-local.ps1 or docker compose --profile test run --rm e2e.');
}
export default defineConfig({
  testDir: "./e2e",
  timeout: 45000,
  workers: 2,
  use: {
    baseURL: isolatedURL,
    headless: true,
    launchOptions: { executablePath: process.env.CHROMIUM_PATH },
    trace: "retain-on-failure",
  },
  reporter: [["list"]],
  outputDir: "test-results/browser",
});




