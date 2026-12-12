import { test, expect } from "@playwright/test";
import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

test("final export mastering, quality report and human approval", async ({
  page,
  request,
}) => {
  test.setTimeout(180000);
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
  await page.goto("/");
  await page
    .getByLabel("Studio access token")
    .fill(process.env.MUSICSTUDIO_API_TOKEN || "local-development-only");
  await page.getByRole("button", { name: "Open workspace" }).click();
  await page
    .getByRole("heading", { name: "Your next great production starts here." })
    .waitFor();
  await page.goto(`/productions/${project.id}/finishing`);
  await page.getByLabel("Visible credits entry").selectOption(credit);
  await page
    .getByLabel(
      "I reviewed source color: this is an SDR production. HDR finishing is unsupported.",
    )
    .check();
  await page.getByRole("button", { name: "Run finishing preflight" }).click();
  await expect(
    page.getByRole("heading", { name: "Preflight results" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Queue final export" }).click();
  const card = page.locator(".finish-card").first();
  await expect(
    card.getByRole("heading", { name: "Final v1 · 1080p" }),
  ).toBeVisible();
  await expect(card.getByText("Technical QC:", { exact: false })).toContainText(
    "passed",
    { timeout: 120000 },
  );
  await card.getByText("Quality measurements & continuity findings").click();
  await expect(
    card.getByText("1920 × 1080 · 25 fps · 2.000s · Full decode passed"),
  ).toBeVisible();
  await expect(
    card.getByRole("button", { name: "Approve final export" }),
  ).toBeVisible();
  const video = card.getByLabel("Final video v1");
  await video.evaluate((v: HTMLVideoElement) => {
    v.muted = true;
    v.load();
    return v.play();
  });
  await expect
    .poll(() => video.evaluate((v: HTMLVideoElement) => v.readyState))
    .toBeGreaterThan(0);
  await video.evaluate((v: HTMLVideoElement) => v.pause());
  const download = page.waitForEvent("download");
  await card.getByRole("button", { name: "Download quality report" }).click();
  expect((await download).suggestedFilename()).toBe("quality-v1.json");
  for (const checkbox of await card.getByRole("checkbox").all())
    await checkbox.check();
  await card
    .getByLabel("Final review note")
    .fill(
      "Reviewed the actual final master, credits, continuity and all warnings.",
    );
  await card.getByRole("button", { name: "Approve final export" }).click();
  await expect(
    card.getByText("Approved final master.", { exact: false }),
  ).toBeVisible();
  await expect(
    card.getByRole("link", { name: "Download approved MP4" }),
  ).toBeVisible();
  const finalRow = (
    await (
      await request.get(`/api/v1/productions/${project.id}/exports`, {
        headers,
      })
    ).json()
  )[0];
  writeFileSync(
    "test-results/phase6-ids.json",
    JSON.stringify({ production_id: project.id, export_id: finalRow.id }),
  );
  await page.screenshot({
    path: "test-results/phase6-finishing.png",
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
  await page.screenshot({
    path: "test-results/phase6-mobile.png",
    fullPage: true,
  });
});
