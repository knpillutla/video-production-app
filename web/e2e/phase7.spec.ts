import { test, expect } from "@playwright/test";
import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

test("YouTube editorial package, Unicode thumbnails and reviewed Shorts", async ({
  page,
  request,
}) => {
  test.setTimeout(240000);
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
  const take = await request.post(
    `/api/v1/productions/${project.id}/media/imports`,
    {
      headers,
      data: {
        filename: "camera-a.mp4",
        kind: "video",
        license_evidence: "Owned synthetic fixture recording",
        venue_release: "Private studio released",
        performer_release: "Synthetic cast released",
      },
    },
  );
  expect(take.status()).toBe(201);
  const clip = await take.json();
  expect(
    (
      await request.put(`/api/v1/media/${clip.id}/original`, {
        headers: { ...headers, "Content-Type": "application/octet-stream" },
        data: readFileSync(
          fileURLToPath(new URL("./fixtures/camera-a.mp4", import.meta.url)),
        ),
      })
    ).status(),
  ).toBe(202);
  await expect
    .poll(
      async () =>
        (
          await (
            await request.get(`/api/v1/media/${clip.id}`, { headers })
          ).json()
        ).status,
      { timeout: 60000 },
    )
    .toBe("draft");
  expect(
    (
      await request.post(`/api/v1/media/${clip.id}/approve`, {
        headers,
        data: {
          identity_checked: true,
          rights_checked: true,
          review_note: "Checked original recording and releases",
        },
      })
    ).status(),
  ).toBe(200);
  const picture = crypto.randomUUID(),
    titles = crypto.randomUUID(),
    credit = crypto.randomUUID();
  const edit = await (
    await request.post(`/api/v1/productions/${project.id}/edits`, {
      headers,
      data: {
        recipe: {
          duration_seconds: 2,
          tracks: [
            { id: picture, name: "Original recording", kind: "video" },
            { id: titles, name: "Credits", kind: "text" },
          ],
          entries: [
            {
              id: crypto.randomUUID(),
              track_id: picture,
              clip_id: clip.id,
              start: 0,
              source_out: 2,
            },
            {
              id: credit,
              track_id: titles,
              start: 0,
              source_out: 2,
              text: "Music and video: Studio test",
              y: 0.8,
              height: 0.18,
              font_size: 36,
            },
          ],
          markers: [{ seconds: 0, kind: "chapter", label: "Opening" }],
        },
      },
    })
  ).json();
  expect(
    (
      await request.post(`/api/v1/edits/${edit.id}/approve`, { headers })
    ).status(),
  ).toBe(200);
  const exported = await (
    await request.post(`/api/v1/edits/${edit.id}/exports`, {
      headers,
      data: {
        resolution: "1080p",
        credits_entry_id: credit,
        source_color_reviewed: true,
      },
    })
  ).json();
  await expect
    .poll(
      async () =>
        (
          await (
            await request.get(`/api/v1/exports/${exported.id}`, { headers })
          ).json()
        ).status,
      { timeout: 120000 },
    )
    .toBe("needs_review");
  expect(
    (
      await request.post(`/api/v1/exports/${exported.id}/approve`, {
        headers,
        data: {
          identity_continuity: true,
          costumes_instruments_stage: true,
          lip_sync_av_sync: true,
          vocals_and_mix: true,
          crowd_motion_frames: true,
          subtitles_credits_rights: true,
          warnings_reviewed: true,
          note: "Reviewed synthetic test final before editorial packaging",
        },
      })
    ).status(),
  ).toBe(200);
  await page.goto("/");
  await page
    .getByLabel("Studio access token")
    .fill(process.env.MUSICSTUDIO_API_TOKEN || "local-development-only");
  await page.getByRole("button", { name: "Open workspace" }).click();
  await page
    .getByRole("heading", { name: "Your next great production starts here." })
    .waitFor();
  await page.goto(`/productions/${project.id}/publishing`);
  await page.getByLabel("Editorial language").selectOption("te");
  await page.getByLabel("Song type", { exact: true }).fill("love song");
  await page.getByLabel("Mood", { exact: true }).fill("soulful");
  await page.getByLabel("Theme", { exact: true }).fill("reunion");
  await page.getByLabel("Thumbnail overlay text").fill("తెలుగు సంగీతం");
  await page
    .getByRole("button", { name: "Generate titles & thumbnails" })
    .click();
  await expect(
    page.getByText("Package v1: draft", { exact: true }),
  ).toBeVisible({ timeout: 60000 });
  await expect(page.locator(".thumbnail-option img")).toHaveCount(3);
  await expect
    .poll(() =>
      page
        .locator(".thumbnail-option img")
        .first()
        .evaluate((i: HTMLImageElement) => i.naturalWidth),
    )
    .toBe(1280);
  await page
    .getByLabel("Chosen title", { exact: true })
    .fill("తెలుగు సంగీతం | Original studio performance");
  await page
    .getByRole("button", { name: "Save new editorial version" })
    .click();
  await expect(
    page.getByText("Package v2: draft", { exact: true }),
  ).toBeVisible();
  const approval = page.locator("form").filter({
    has: page.getByRole("button", {
      name: "Approve saved publishing package",
    }),
  });
  for (const box of await approval.getByRole("checkbox").all())
    await box.check();
  await approval
    .getByLabel("Editorial approval note")
    .fill(
      "Checked actual thumbnails, metadata, captions, rights and disclosure.",
    );
  await approval
    .getByRole("button", { name: "Approve saved publishing package" })
    .click();
  await expect(
    page.getByText("Package v2: approved", { exact: true }),
  ).toBeVisible();
  const download = page.waitForEvent("download");
  await page
    .getByRole("button", { name: "Download editorial package ZIP" })
    .click();
  expect((await download).suggestedFilename()).toBe("youtube-package-v2.zip");
  await page
    .getByLabel("Clip title", { exact: true })
    .fill("Telugu reviewed short");
  await page.getByLabel("Clip duration (seconds)").fill("1");
  await page.getByRole("button", { name: "Render promotional clip" }).click();
  const clipCard = page.locator(".publish-card").filter({
    has: page.getByRole("heading", { name: "Telugu reviewed short" }),
  });
  await expect(
    clipCard.getByText("short · draft", { exact: true }),
  ).toBeVisible({ timeout: 60000 });
  await expect
    .poll(() =>
      clipCard.locator("video").evaluate((v: HTMLVideoElement) => v.readyState),
    )
    .toBeGreaterThan(0);
  await clipCard.getByRole("checkbox").check();
  await clipCard
    .getByLabel("Clip review note")
    .fill("Reviewed framing, audio, credits and rights in this clip.");
  await clipCard
    .getByRole("button", { name: "Approve promotional clip" })
    .click();
  await expect(
    clipCard.getByText("short · approved", { exact: true }),
  ).toBeVisible();
  const packages = await (
    await request.get(`/api/v1/productions/${project.id}/youtube/packages`, {
      headers,
    })
  ).json();
  const clips = await (
    await request.get(`/api/v1/productions/${project.id}/youtube/clips`, {
      headers,
    })
  ).json();
  writeFileSync(
    "test-results/phase7-ids.json",
    JSON.stringify({
      production_id: project.id,
      package_id: packages[0].id,
      clip_id: clips[0].id,
    }),
  );
  await page.screenshot({
    path: "test-results/phase7-publishing.png",
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
  await page.screenshot({
    path: "test-results/phase7-mobile.png",
    fullPage: true,
  });
  await page
    .getByRole("link", { name: "Channels, calendar & analytics" })
    .click();
  await expect(
    page.getByRole("heading", { name: "YouTube releases & performance" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Connect YouTube channel" }),
  ).toBeVisible();
});
