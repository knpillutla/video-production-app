import { test, expect } from "@playwright/test";
function wav() {
  const frames = 16000;
  const b = Buffer.alloc(44 + frames * 4);
  b.write("RIFF");
  b.writeUInt32LE(b.length - 8, 4);
  b.write("WAVEfmt ", 8);
  b.writeUInt32LE(16, 16);
  b.writeUInt16LE(1, 20);
  b.writeUInt16LE(2, 22);
  b.writeUInt32LE(16000, 24);
  b.writeUInt32LE(64000, 28);
  b.writeUInt16LE(4, 32);
  b.writeUInt16LE(16, 34);
  b.write("data", 36);
  b.writeUInt32LE(frames * 4, 40);
  for (let i = 0; i < frames; i++) {
    const sample = Math.round(
      10000 * Math.sin((2 * Math.PI * 440 * i) / 16000),
    );
    b.writeInt16LE(sample, 44 + i * 4);
    b.writeInt16LE(sample, 46 + i * 4);
  }
  return b;
}

test("lyrics revisions and licensed audio imports complete without paid generation", async ({
  page,
  request,
}) => {
  test.setTimeout(120000);
  page.setDefaultTimeout(15000);
  const headers = {
    Authorization: `Bearer ${process.env.MUSICSTUDIO_API_TOKEN || "local-development-only"}`,
  };
  const stamp = Date.now();
  await page.goto("/");
  await page
    .getByLabel("Studio access token")
    .fill(process.env.MUSICSTUDIO_API_TOKEN || "local-development-only");
  await page.getByRole("button", { name: "Open workspace" }).click();
  await page
    .getByRole("heading", { name: "Your next great production starts here." })
    .waitFor();
  await page.goto("/lyrics");
  await page
    .getByLabel("Lyrics title", { exact: true })
    .fill(`Original Telugu ${stamp}`);
  await page
    .getByRole("combobox", { name: "Lyrics language", exact: true })
    .fill("te");
  await page.getByLabel("Theme", { exact: true }).fill("Hope and friendship");
  await page.getByRole("button", { name: "Create lyrics document" }).click();
  await expect(
    page.getByRole("heading", { name: `Original Telugu ${stamp}` }),
  ).toBeVisible();
  await page
    .getByRole("textbox", { name: "Section text", exact: true })
    .fill("మన స్నేహం మన పాట");
  await page
    .getByRole("textbox", { name: "Transliteration", exact: true })
    .fill("Mana sneham mana paata");
  await page
    .getByRole("textbox", { name: "Translation", exact: true })
    .fill("Our friendship, our song");
  await page
    .getByLabel("Originality / editing provenance")
    .fill("Original text authored for this test");
  await page.getByRole("button", { name: "Save new lyrics version" }).click();
  await expect(page.getByLabel("Lyrics version")).toContainText(
    "Version 1 · draft",
  );
  await page
    .getByRole("button", { name: "Approve lyrics", exact: true })
    .click();
  await expect(page.getByLabel("Lyrics version")).toContainText("approved");
  const download = page.waitForEvent("download");
  await page
    .getByRole("button", { name: "Export provider-ready lyrics" })
    .click();
  expect((await download).suggestedFilename()).toBe("lyrics-v1.txt");
  await page
    .getByRole("textbox", { name: "Section text", exact: true })
    .fill("మన కొత్త ఆశల పాట");
  await page.getByRole("button", { name: "Save new lyrics version" }).click();
  await expect(page.getByLabel("Lyrics version")).toContainText(
    "Version 2 · draft",
  );
  const documentId = page.url().split("/").pop();
  const versions = await (
    await request.get(`/api/v1/lyrics/${documentId}/versions`, { headers })
  ).json();
  expect(versions[1].status).toBe("approved");
  expect(versions[1].content.sections[0].text).toBe("మన స్నేహం మన పాట");
  await page.goto("/songs");
  await page
    .getByLabel("Song title", { exact: true })
    .fill(`Original master ${stamp}`);
  await page.getByRole("button", { name: "Create song", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: `Original master ${stamp}` }),
  ).toBeVisible();
  await page.getByLabel("Audio file", { exact: true }).setInputFiles({
    name: "original.wav",
    mimeType: "audio/wav",
    buffer: wav(),
  });
  await page
    .getByRole("textbox", {
      name: "License / permission evidence",
      exact: true,
    })
    .fill("Owned synthetic stereo recording");
  await page.getByRole("button", { name: "Import and analyze audio" }).click();
  await expect(
    page.getByRole("heading", { name: "Audio analysis · revision 1" }),
  ).toBeVisible({ timeout: 60000 });
  await expect(page.getByLabel("Audio version")).toContainText("draft");
  await expect(page.getByRole("img", { name: "Audio waveform" })).toBeVisible();
  await expect
    .poll(() =>
      page.locator("audio").evaluate((a: HTMLAudioElement) => a.readyState),
    )
    .toBeGreaterThanOrEqual(1);
  await page
    .getByRole("button", { name: "Approve audio", exact: true })
    .click();
  await expect(page.getByLabel("Audio version")).toContainText("approved");
  const audioDownload = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download original audio" }).click();
  expect((await audioDownload).suggestedFilename()).toMatch(/\.wav$/);
  await page.getByText("Correct tempo and timing", { exact: true }).click();
  await page.getByLabel("Corrected tempo (BPM)").fill("120");
  await page
    .getByRole("textbox", {
      name: "Corrected beat positions (seconds, comma separated)",
      exact: true,
    })
    .fill("0, 0.5");
  await page
    .getByLabel("Correction evidence / note")
    .fill("Manually verified timing");
  await page.getByRole("button", { name: "Save timing revision" }).click();
  await expect(
    page.getByRole("heading", { name: "Audio analysis · revision 2" }),
  ).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("Audio version")).toContainText("approved");
  await expect(
    page.getByRole("heading", { name: "Audio analysis · revision 2" }),
  ).toBeVisible();
  await page.screenshot({
    path: "test-results/phase3-song.png",
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
  await page.screenshot({
    path: "test-results/phase3-mobile.png",
    fullPage: true,
  });
  await page.goto("/providers");
  await expect(
    page.getByRole("row").filter({ hasText: "musicapi" }),
  ).toContainText("music");
  await expect(
    page.getByRole("row").filter({ hasText: "lyrics" }),
  ).toContainText(/openai|gemini/);
});
