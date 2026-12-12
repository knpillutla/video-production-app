import { test, expect } from "@playwright/test";

test("world-language typeahead, custom culture and fresh band ideas preserve user choices", async ({
  page,
  request,
}) => {
  const token = process.env.MUSICSTUDIO_API_TOKEN || "local-development-only";
  await page.goto("/");
  await page.getByLabel("Studio access token").fill(token);
  await page.getByRole("button", { name: "Open workspace" }).click();
  await page.goto("/performers?create=1");
  await page.getByLabel("Performer type").selectOption("band");
  const language = page.getByRole("combobox", {
    name: "Singing language",
    exact: true,
  });
  const name = page.getByLabel("Artist or band name");
  await name.fill("My own band");
  for (const label of [
    "Tamil",
    "Kannada",
    "Malayalam",
    "Hindi",
    "English",
    "Japanese",
    "Swahili",
    "French",
  ]) {
    await language.fill(label);
    await page
      .getByRole("option", { name: new RegExp(`^${label}[^a-z]`) })
      .first()
      .click();
    await expect(
      page.getByText(`${label} band name ideas`, { exact: true }),
    ).toBeVisible();
    await expect(name).toHaveValue("My own band");
  }
  await language.fill("es");
  await language.press("Enter");
  await expect(
    page.getByText("Spanish band name ideas", { exact: true }),
  ).toBeVisible();
  const culture = page.getByRole("combobox", { name: "Culture", exact: true });
  await culture.fill("Mexican");
  await page.getByRole("option", { name: "Mexican", exact: true }).click();
  await culture.fill("Mexican coastal / acoustic fusion");
  await name.click();
  await expect(culture).toHaveValue("Mexican coastal / acoustic fusion");
  await page
    .getByLabel("Additional Creative Instructions")
    .fill("Soulful acoustic band, linen clothing, comfortable seating");
  const choices = page.locator(".band-name-option");
  await expect(choices).toHaveCount(6);
  const before = await choices.allTextContents();
  await page.getByRole("button", { name: "More ideas", exact: true }).click();
  expect(await choices.allTextContents()).not.toEqual(before);
  await expect(name).toHaveValue("My own band");
  const chosen = await choices.first().locator("strong").innerText();
  await choices.first().click();
  await expect(name).toHaveValue(chosen);
  await page.screenshot({
    path: "test-results/band-names.png",
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
  const created = page.waitForResponse(
    (r) =>
      r.url().endsWith("/api/v1/performers") && r.request().method() === "POST",
  );
  await page
    .getByRole("button", { name: "Create artist", exact: true })
    .click();
  const response = await created;
  expect(response.status()).toBe(201);
  const artist = await response.json();
  expect(artist.languages).toEqual(["es"]);
  expect(artist.culture).toBe("Mexican coastal / acoustic fusion");
  expect(artist.name).toBe(chosen);
  const saved = await request.get(
    `/api/v1/performers/${artist.id}/creative-instructions`,
    { headers: { Authorization: `Bearer ${token}` } },
  );
  expect(JSON.stringify(await saved.json())).toContain("linen clothing");
});
