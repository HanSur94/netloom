import { expect, test } from "./helpers";

const status = (stale: boolean) => ({ ok: true, stale, missing: false, message: "" });

test("a stale build shows a banner with the build command", async ({ page }) => {
  await page.route("**/api/v1/build", (r) => r.fulfill({ json: status(true) }));
  await page.goto("/v6/");
  const banner = page.locator("#build-banner");
  await expect(banner).toBeVisible();
  await expect(banner).toContainText("older than the code");
  await expect(banner).toContainText("npm --prefix web run build");
});

test("the freshly built client shows no banner", async ({ page }) => {
  await page.goto("/v6/");
  await expect(page.locator("#live")).toContainText("live");
  await expect(page.locator("#build-banner")).toBeHidden();
});

test("an unreachable status endpoint shows no banner", async ({ page }) => {
  await page.route("**/api/v1/build", (r) => r.abort());
  await page.goto("/v6/");
  await expect(page.locator("#live")).toContainText("live");
  await expect(page.locator("#build-banner")).toBeHidden();
});
