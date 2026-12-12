import { test, expect } from "@playwright/test";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

test("concert direction plans, stage revisions and approvals persist", async ({
  page,
  request,
}) => {
  test.setTimeout(90000);
  const headers = {
    Authorization: `Bearer ${process.env.MUSICSTUDIO_API_TOKEN || "local-development-only"}`,
  };
  const artist = await (
    await request.post("/api/v1/performers", {
      headers,
      data: {
        name: `Direction E2E ${Date.now()}`,
        performer_type: "solo",
        members: [
          { name: "Lead", role: "lead vocal", instruments: ["guitar"] },
        ],
      },
    })
  ).json();
  const identity = await (
    await request.post(`/api/v1/performers/${artist.id}/identities`, {
      headers,
    })
  ).json();
  const png = readFileSync(
    fileURLToPath(new URL("./fixtures/reference.png", import.meta.url)),
  ).toString("base64");
  const ref = await request.post(
    `/api/v1/identities/${identity.id}/references`,
    {
      headers,
      data: {
        member_id: identity.members[0].member_id,
        image_base64: png,
        permission_evidence: "Owned synthetic test fixture",
      },
    },
  );
  expect(ref.status()).toBe(201);
  expect(
    (
      await request.post(`/api/v1/identities/${identity.id}/approve`, {
        headers,
      })
    ).status(),
  ).toBe(200);
  const project = await (
    await request.post("/api/v1/productions", {
      headers,
      data: {
        title: "Concert direction test",
        performer_id: artist.id,
        identity_version_id: identity.id,
        format_key: "hybrid_music_video",
      },
    })
  ).json();
  await request.post(`/api/v1/looks/${project.look_bible.id}/approve`, {
    headers,
  });
  await page.goto("/");
  await page
    .getByLabel("Studio access token")
    .fill(process.env.MUSICSTUDIO_API_TOKEN || "local-development-only");
  await page.getByRole("button", { name: "Open workspace" }).click();
  await page
    .getByRole("heading", { name: "Your next great production starts here." })
    .waitFor();
  await page.goto(`/productions/${project.id}`);
  await page.getByRole("link", { name: "Open direction studio" }).click();
  await page.getByLabel("Item 1 title").fill("తెలుగు opening");
  await page.getByRole("button", { name: "Add setlist item" }).click();
  await page.getByLabel("Item 2 title").fill("Encore");
  await page
    .getByRole("button", { name: "Generate direction plan", exact: true })
    .click();
  await expect(
    page.getByRole("heading", { name: "Storyboard · v1 · draft" }),
  ).toBeVisible();
  await expect(page.locator(".shot-card")).toHaveCount(30);
  await expect(
    page.getByRole("img", {
      name: "Stage layout showing performers, cameras, lighting and audience",
    }),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Approve direction", exact: true })
    .click();
  await expect(
    page.getByRole("heading", { name: "Storyboard · v1 · approved" }),
  ).toBeVisible();
  await page
    .getByText(
      "Edit stage geometry, positions, lights, microphones and cameras",
      { exact: true },
    )
    .click();
  const stage = JSON.parse(
    await page.getByRole("textbox", { name: "Stage configuration", exact: true }).inputValue(),
  );
  stage.led_backdrop = "Original golden waves";
  await page
    .getByRole("textbox", { name: "Stage configuration", exact: true })
    .fill(JSON.stringify(stage));
  await page
    .getByRole("button", { name: "Save stage as new direction version" })
    .click();
  await expect(
    page.getByRole("heading", { name: "Storyboard · v2 · draft" }),
  ).toBeVisible();
  if (!(await page.getByLabel("Reusable stage name").isVisible()))
    await page
      .getByText(
        "Edit stage geometry, positions, lights, microphones and cameras",
        { exact: true },
      )
      .click();
  await page.getByLabel("Reusable stage name").fill(`Stage ${Date.now()}`);
  await page
    .getByRole("button", { name: "Save reusable stage profile" })
    .click();
  await page
    .getByRole("button", { name: "Approve stage", exact: true, disabled: false })
    .first()
    .click();
  await page.reload();
  await expect(
    page.getByRole("heading", { name: "Storyboard · v2 · draft" }),
  ).toBeVisible();
  await expect(
    page.getByText("Original golden waves", { exact: false }).first(),
  ).toBeVisible();
  const history = await (
    await request.get(`/api/v1/productions/${project.id}/direction`, {
      headers,
    })
  ).json();
  expect(history).toHaveLength(2);
  expect(history[1].status).toBe("approved");
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export plan" }).click();
  expect((await download).suggestedFilename()).toBe("direction-v2.json");
  await page.screenshot({
    path: "test-results/phase4-direction.png",
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  const overflow = await page.evaluate(() => [...document.querySelectorAll('main *')].filter(e => e.getBoundingClientRect().right > innerWidth + 1).map(e=>({tag:e.tagName, class:e.className, right:e.getBoundingClientRect().right})).slice(0,10));
  expect(overflow).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  await page.screenshot({
    path: "test-results/phase4-mobile.png",
    fullPage: true,
  });
});
