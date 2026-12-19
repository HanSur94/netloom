import type { Page, Route } from "@playwright/test";
import { expect, open, test } from "./helpers";

const LABEL = "Hand off to another EDA tool…";
const BASE = "/api/v1/pcb/export-handoff";

async function mock(page: Page, final: Record<string, unknown>, posts: { file: string }[]) {
  await page.route(`**${BASE}`, async (route: Route) => {
    posts.push(route.request().postDataJSON());
    await route.fulfill({ json: { ok: true, job: { id: "h1", state: "running", format: "zip", file: "rc_led.kicad_pcb", phase: "fab data", elapsed_s: 0 } } });
  });
  await page.route(`**${BASE}/h1`, (route: Route) =>
    route.fulfill({ json: { ok: true, job: { id: "h1", format: "zip", file: "rc_led.kicad_pcb", phase: "done", elapsed_s: 1, ...final } } }));
  await page.route(`**${BASE}/h1/download`, (route: Route) =>
    route.fulfill({ body: "PK", headers: { "Content-Type": "application/zip", "Content-Disposition": 'attachment; filename="rc_led-handoff.zip"' } }));
}

const entry = async (page: Page) => {
  await page.locator("#menu-btn").click();
  return page.locator("#menu").getByRole("menuitem", { name: LABEL });
};

test("the Export group offers the hand-off and a run POSTs the file, polls and downloads the ZIP", async ({ page }) => {
  await open(page, "pcb");
  const posts: { file: string }[] = [];
  await mock(page, { state: "done", download: `${BASE}/h1/download`, filename: "rc_led-handoff.zip", warnings: [] }, posts);
  const item = await entry(page);
  await expect(item).toBeVisible();
  await expect(item).toBeEnabled();
  const dl = page.waitForEvent("download");
  await item.click();
  expect((await dl).suggestedFilename()).toBe("rc_led-handoff.zip");
  expect(posts).toHaveLength(1);
  expect(posts[0].file).toMatch(/\.kicad_pcb$/);
  await expect(page.locator("#toast")).toHaveText("rc_led-handoff.zip saved");
});

test("a done job with warnings downloads and lists the warnings in the Log", async ({ page }) => {
  await open(page, "pcb");
  await mock(page, { state: "done", download: `${BASE}/h1/download`, filename: "rc_led-handoff.zip", warnings: ["ODB++ failed: boom"] }, []);
  const dl = page.waitForEvent("download");
  await (await entry(page)).click();
  await dl;
  await expect(page.locator("#toast")).toContainText("saved with 1 warning");
  await expect(page.locator("#toast")).not.toHaveClass(/bad/);
  await page.locator("#menu-btn").click();
  await page.locator("#menu").getByRole("menuitem", { name: "Log" }).click();
  await expect(page.locator("#log .log-row.bad")).toContainText("ODB++ failed: boom");
});

test("an error response (kicad-cli missing) shows a red toast and downloads nothing", async ({ page }) => {
  await open(page, "pcb");
  await page.route(`**${BASE}`, (route: Route) =>
    route.fulfill({ status: 503, json: { ok: false, reason: "kicad-cli (KiCad 10) is not installed" } }));
  let downloaded = false;
  page.on("download", () => { downloaded = true; });
  await (await entry(page)).click();
  await expect(page.locator("#toast")).toContainText("Hand off to another EDA tool failed:");
  await expect(page.locator("#toast")).toHaveClass(/bad/);
  expect(downloaded).toBe(false);
});

test("a failed job shows its message", async ({ page }) => {
  await open(page, "pcb");
  await mock(page, { state: "failed", message: "disk full" }, []);
  await (await entry(page)).click();
  await expect(page.locator("#toast")).toHaveText("Hand off to another EDA tool failed: disk full");
});
