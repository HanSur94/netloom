// 3D view: the kicad-cli glTF loads with every part's model, the camera
// controls work, and a footprint whose model is missing gets a stand-in.

import { expect, open, test } from "./helpers";

test("the board loads in 3D with all part models; view buttons and zoom work", async ({ page }) => {
  const glb = page.waitForResponse((r) => r.url().includes("/api/v1/pcb/3d?"), { timeout: 120_000 });
  await open(page, "3d");
  const res = await glb;
  expect(res.status()).toBe(200);
  expect(res.headers()["content-type"]).toContain("model/gltf-binary");
  await expect(page.locator("#st-hint")).toContainText("3D view", { timeout: 120_000 });
  const info = await (await page.request.get("/api/v1/pcb/3d-info?file=rc_led.kicad_pcb")).json();
  expect(info.with_model.sort()).toEqual(["C1", "D1", "J1", "R1"]);
  await expect(page.locator('[data-ws="3d"] .missing3d')).toBeHidden();
  const canvas = page.locator('[data-ws="3d"] .view3d canvas');
  await expect(canvas).toBeVisible();
  const box = (await canvas.boundingBox())!;
  for (const act of ["top", "bottom", "fit"]) await page.locator(`[data-ws="3d"] [data-act="${act}"]`).click();
  await page.locator("body").press("t");
  await page.locator("body").press("b");
  // close-up and far away: the near / far planes follow the camera
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  for (let i = 0; i < 8; i++) await page.mouse.wheel(0, -600);
  for (let i = 0; i < 16; i++) await page.mouse.wheel(0, 600);
  // orbit
  await page.mouse.down();
  await page.mouse.move(box.x + box.width / 2 + 120, box.y + box.height / 2 + 40, { steps: 6 });
  await page.mouse.up();
  const pixels = await canvas.screenshot();
  expect(pixels.length).toBeGreaterThan(5000);
});

test("the Highlight copper toggle is off at first, and stays on after a reload", async ({ page }) => {
  await open(page, "3d");
  await expect(page.locator("#st-hint")).toContainText("3D view", { timeout: 120_000 });
  const toggle = page.locator('[data-ws="3d"] [data-act="highlight-copper"]');
  await expect(toggle).toHaveAttribute("aria-pressed", "false");
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-pressed", "true");
  await page.reload();
  await open(page, "3d");
  await expect(page.locator("#st-hint")).toContainText("3D view", { timeout: 120_000 });
  await expect(toggle).toHaveAttribute("aria-pressed", "true");
  for (const act of ["top", "bottom", "fit"]) await page.locator(`[data-ws="3d"] [data-act="${act}"]`).click();
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-pressed", "false");
});

test("a footprint with a missing model gets a stand-in box and is listed", async ({ page }) => {
  await open(page, "3d", "nomodel.kicad_pcb");
  await expect(page.locator("#st-hint")).toContainText("3D view", { timeout: 120_000 });
  const panel = page.locator('[data-ws="3d"] .missing3d');
  await expect(panel).toBeVisible();
  await expect(panel).toContainText("1 part without 3D model");
  await panel.locator("summary").click();
  await expect(panel).toContainText("D1");
  await expect(panel).toContainText("NoSuchModel.step");
  const info = await (await page.request.get("/api/v1/pcb/3d-info?file=nomodel.kicad_pcb")).json();
  expect(info.with_model.sort()).toEqual(["C1", "J1", "R1"]);
  expect(info.missing[0].bbox).toHaveLength(4);
  await page.locator('[data-ws="3d"] [data-act="reload"]').click();
  await expect(panel).toContainText("D1");
});

test("a STEP export starts from the 3D toolbar, finishes and downloads the STEP file", async ({ page }) => {
  await open(page, "3d");
  await expect(page.locator("#st-hint")).toContainText("3D view", { timeout: 120_000 });
  await page.locator('[data-ws="3d"] [data-export="step"]').click();
  const panel = page.locator('[data-ws="3d"] .export3d');
  await expect(panel).toContainText("STEP");
  await expect(panel).toContainText("rc_led.kicad_pcb");
  const link = panel.locator("a[data-download]");
  await expect(link).toBeVisible({ timeout: 300_000 });
  await expect(panel).toContainText("done");
  const href = (await link.getAttribute("href"))!;
  const [download] = await Promise.all([page.waitForEvent("download"), link.click()]);
  expect(download.suggestedFilename()).toBe("rc_led.step");  const body = (await (await page.request.get(href)).body()).toString("latin1");
  expect(body.length).toBeGreaterThan(1000);
  expect(body.trimStart().startsWith("ISO-10303-21")).toBe(true);
});

test("the command menu offers the 3D export and a failing job shows its message", async ({ page }) => {
  const job = (state: string, extra: object) => ({ ok: true, job: { id: "bad", state, format: "vrml", file: "rc_led.kicad_pcb", phase: state, elapsed_s: 1, ...extra } });
  await page.route("**/api/v1/pcb/export3d", (route) => route.fulfill({ json: job("running", {}) }));
  await page.route("**/api/v1/pcb/export3d/bad", (route) => route.fulfill({ json: job("failed", { message: "kicad-cli not installed" }) }));
  await open(page, "pcb");
  await page.locator("#menu-btn").click();
  await expect(page.locator("#menu")).toContainText("Export board as 3D (STEP)");
  await page.locator("#menu").getByRole("menuitem", { name: /Export board as 3D \(VRML\)/ }).click();
  const panel = page.locator('[data-ws="3d"] .export3d');
  await expect(panel).toContainText("failed");
  await expect(panel).toContainText("kicad-cli not installed");
  await page.locator("#log-btn").click();
  await expect(page.locator("#log")).toContainText("3D export (VRML) failed: kicad-cli not installed");
  // the workbench stays usable
  await page.locator('#views [data-view="pcb"]').click();
  await expect(page.locator('#views [data-view="pcb"]')).toHaveClass(/sel/);
});
