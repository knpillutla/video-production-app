import { test, expect } from "@playwright/test";

test("band image count and cost are reviewed before approval", async ({
  page,
  request,
}) => {
  const token = process.env.MUSICSTUDIO_API_TOKEN || "local-development-only";
  const headers = { Authorization: `Bearer ${token}` };
  const artist = await (
    await request.post("/api/v1/performers", {
      headers,
      data: {
        name: `Image Plan E2E ${Date.now()}`,
        performer_type: "band",
        languages: ["te"],
        culture: "Telangana",
        members: Array.from({ length: 7 }, (_, index) => ({
          name: `Character ${index + 1}`,
        })),
      },
    })
  ).json();
  let planned = false;
  let approved = false;
  const planId = crypto.randomUUID();
  const plan = {
    id: planId,
    status: "proposed",
    identity_id: null,
    group_asset_id: null,
    estimate_microusd: 45000,
    provider: { platform: "fal", model: "fal-ai/z-image/turbo" },
    checkpoint: {},
    payload: {
      character_count: 7,
      image_count: 8,
      unit_estimate_microusd: 5000,
      image_estimates_microusd: [10000, 5000, 5000, 5000, 5000, 5000, 5000, 5000],
      quality: "1920x1024 wide master · 768x1024 portraits · 8 steps",
      resolved_style: "soulful",
      request: {
        performance_style: "soulful",
        instructions: "Comfortable seating",
      },
      context: {
        language_names: ["Telugu"],
        culture: "Telangana",
        region: "",
        artist_instructions: "Soulful acoustic session",
      },
      members: artist.members.map((member: { id: string; name: string }) => ({
        member_id: member.id,
        name: member.name,
        role: "performer",
        instruments: [],
      })),
      cost_note: "Fixture studio reserve, not a provider invoice.",
    },
  };
  // Cost/approval UI contract is mocked. No live image proposal or worker is approved.
  await page.route(
    `**/api/v1/performers/${artist.id}/image-plans*`,
    async (route) => {
      if (route.request().method() === "POST") planned = true;
      await route.fulfill({
        json:
          route.request().method() === "POST" ? plan : planned ? [plan] : [],
      });
    },
  );
  await page.route("**/api/v1/budget", (route) =>
    route.fulfill({
      json: {
        limit_microusd: 100000000,
        spent_microusd: 0,
        reserved_microusd: 0,
      },
    }),
  );
  await page.route(
    `**/api/v1/identity-image-plans/${planId}/approve`,
    async (route) => {
      expect(route.request().postDataJSON()).toEqual({
        acknowledge_paid_operation: true,
        acknowledge_external_transfer: true,
        fictional_character_rights_reviewed: true,
      });
      approved = true;
      await route.fulfill({ json: { ...plan, status: "approved" } });
    },
  );
  await page.goto("/");
  await page.getByLabel("Studio access token").fill(token);
  await page.getByRole("button", { name: "Open workspace" }).click();
  await page.goto(`/performers/${artist.id}`);
  await page
    .getByRole("button", { name: "Plan band images · 7 characters" })
    .click();
  await expect(
    page.getByRole("heading", { name: "7 characters · 8 images" }),
  ).toBeVisible();
  await expect(
    page.getByText("Budget reserve $0.045", { exact: true }),
  ).toBeVisible();
  expect(approved).toBeFalsy();
  const approval = page
    .locator("form")
    .filter({
      has: page.getByRole("button", { name: "Approve & create images" }),
    });
  for (const checkbox of await approval.getByRole("checkbox").all())
    await checkbox.check();
  await page.screenshot({
    path: "test-results/identity-image-plan.png",
    fullPage: true,
  });
  await page.getByRole("button", { name: "Approve & create images" }).click();
  await expect.poll(() => approved).toBeTruthy();
  expect(
    (await request.get(`/api/v1/jobs/${planId}`, { headers })).status(),
  ).toBe(404);
  await page.setViewportSize({ width: 390, height: 844 });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
});

