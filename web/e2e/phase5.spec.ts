import { test, expect } from "@playwright/test";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

test("recorded media ingest, proxy editing, review and versioning", async ({
  page,
  request,
}) => {
  test.setTimeout(120000);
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
  await page.goto(`/productions/${project.id}/media`);
  await page
    .getByLabel("Original media file")
    .setInputFiles(
      fileURLToPath(new URL("./fixtures/camera-a.mp4", import.meta.url)),
    );
  await page
    .getByLabel("License / ownership evidence")
    .fill("Owned studio test recording");
  await page
    .getByLabel("Venue / location release")
    .fill("Private test studio released");
  await page
    .getByLabel("Performer / audience release")
    .fill("Synthetic test cast released");
  await page
    .getByRole("button", { name: "Upload original and queue proxy" })
    .click();
  const card = page
    .locator(".media-card")
    .filter({ has: page.getByRole("heading", { name: "camera-a.mp4" }) });
  await expect(card.getByText("video · recorded · draft")).toBeVisible({
    timeout: 60000,
  });
  await expect
    .poll(() =>
      card.locator("video").evaluate((v: HTMLVideoElement) => v.readyState),
    )
    .toBeGreaterThan(0);
  await card.getByText("Rights, continuity and review").click();
  await card
    .getByLabel(
      "I checked the performer identity, costume, instruments and stage.",
    )
    .check();
  await card.getByLabel("I checked rights and release evidence.").check();
  await card
    .getByLabel("Media review note")
    .fill("Checked identity and release evidence");
  await card.getByRole("button", { name: "Approve media take" }).click();
  await expect(card.getByText("video · recorded · approved")).toBeVisible();
  await page.getByRole("link", { name: "Open timeline editor" }).click();
  await page
    .getByRole("button", { name: "Add camera-a.mp4 to timeline" })
    .first()
    .click();
  await expect(
    page.getByRole("heading", { name: "Clip inspector" }),
  ).toBeVisible();
  await page.getByLabel("Audio gain (dB)").fill("-6");
  await page.getByRole("button", { name: "Apply clip changes" }).click();
  await page.getByRole("button", { name: "Add title", exact: true }).click();
  await page
    .getByLabel("Title / subtitle text")
    .fill("తెలుగు தமிழ் हिन्दी English");
  await page.getByRole("button", { name: "Apply clip changes" }).click();
  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await page.getByRole("button", { name: "Redo", exact: true }).click();
  await page.getByRole("button", { name: "Save new edit version" }).click();
  await expect(
    page.getByText("Saved · v1 · draft", { exact: true }),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Play timeline", exact: true })
    .click();
  await expect
    .poll(() =>
      page
        .locator(".timeline-player video")
        .evaluate((v: HTMLVideoElement) => v.currentTime),
    )
    .toBeGreaterThan(0.2);
  await page.getByRole("button", { name: "Pause timeline" }).click();
  await page.getByRole("button", { name: "Go to start" }).click();
  await page.getByLabel("Review segment duration").fill("2");
  await page.getByRole("button", { name: "Queue review preview" }).click();
  await expect(
    page.getByText("Review proxy: succeeded", { exact: true }),
  ).toBeVisible({ timeout: 60000 });
  await expect
    .poll(() =>
      page
        .getByLabel("Rendered review proxy")
        .evaluate((v: HTMLVideoElement) => v.readyState),
    )
    .toBeGreaterThan(0);
  await page.getByRole("button", { name: "Approve edit version" }).click();
  await expect(
    page.getByText("Saved · v1 · approved", { exact: true }),
  ).toBeVisible();
  await page
    .getByLabel("Review comment", { exact: true })
    .fill("Review the multilingual opening title");
  await page.getByRole("button", { name: "Add timecoded comment" }).click();
  await expect(
    page.getByText("Review the multilingual opening title", { exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Add subtitle", exact: true }).click();
  await page
    .getByLabel("Title / subtitle text")
    .fill("Second version subtitle");
  await page.getByRole("button", { name: "Apply clip changes" }).click();
  await page.getByRole("button", { name: "Save new edit version" }).click();
  await expect(
    page.getByText("Saved · v2 · draft", { exact: true }),
  ).toBeVisible();
  await page.getByLabel("Compare against").selectOption({ label: "Edit v1" });
  await expect(page.locator(".edit-diff")).toContainText("added");
  await page
    .getByRole("combobox", { name: "Edit version", exact: true })
    .selectOption({ label: "Edit v1 · approved" });
  await expect(
    page.getByText("Saved · v1 · approved", { exact: true }),
  ).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({
    path: "test-results/phase5-editor.png",
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(
    page.getByRole("button", { name: "Play timeline", exact: true }),
  ).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
  await page.screenshot({
    path: "test-results/phase5-mobile.png",
    fullPage: true,
  });
});
