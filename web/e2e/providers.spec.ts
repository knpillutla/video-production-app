import { test, expect } from "@playwright/test";

test("provider settings show saved pricing and enabled state without paid calls", async ({ page, request }) => {
  const token = process.env.MUSICSTUDIO_API_TOKEN || "local-development-only";
  const response = await request.get("/api/v1/providers", { headers: { Authorization: `Bearer ${token}` } });
  expect(response.ok()).toBeTruthy();
  const config = await response.json();
  expect(config.pricing_catalog.length).toBeGreaterThan(15);
  expect(JSON.stringify(config)).not.toContain('"api_key"');
  expect(config.roles.filter((r: { role: string }) => r.role !== "text").every((r: { pricing_configured: boolean }) => r.pricing_configured)).toBeTruthy();
  await page.goto("/");
  await page.getByLabel("Studio access token").fill(token);
  await page.getByRole("button", { name: "Open workspace" }).click();
  await page.goto("/providers");
  await expect(page.getByRole("heading", { name: "Choose the right platform for each task." })).toBeVisible();
  await expect(page.locator("thead th").filter({ hasText: /^Enabled$/ })).toBeVisible();
  await expect(page.locator("thead th").filter({ hasText: /^Budget pricing$/ })).toBeVisible();
  await expect(page.getByText("Prices do not expire", { exact: false })).toBeVisible();
  await expect(page.getByText("Estimate", { exact: true }).first()).toBeVisible();
  await page.screenshot({ path: "test-results/providers-pricing.png", fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
});
