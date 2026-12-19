// Show a finished fab job's Gerber layers over the board in the PCB view.
// The job and the layer route are answered by route stubs (no kicad-cli, no gerbonara).

import type { Page } from "@playwright/test";
import { expect, open, test } from "./helpers";

const menu = async (page: Page, name: string) => {
  await page.locator("#menu-btn").click();
  await page.locator("#menu").getByRole("menuitem", { name }).click();
};

const SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><rect width="10" height="10" fill="#0ff"/></svg>';
const job = {
  id: "job 1", state: "done", house: "jlcpcb", file: "rc_led.kicad_pcb", current: null, elapsed_s: 1.5, ready: true,
  steps: [{ name: "drc", state: "done" }, { name: "kicad_fab", state: "done" }, { name: "translate_bom_pnp", state: "done" }, { name: "jlcpcb_audit", state: "done" }],
  zip: "/api/v1/fab/job%201/zip", zip_name: "x.zip", files: [], audit: [], totals: {},
};

async function stub(page: Page, layers: unknown): Promise<{ calls: string[] }> {
  const calls: string[] = [];
  await page.route("**/api/v1/fab/start", (route) => route.fulfill({ json: { ok: true, job } }));
  await page.route("**/api/v1/fab/job%201/layers", async (route) => {
    calls.push(route.request().url());
    if (layers instanceof Object && "status" in (layers as object)) {
      const l = layers as { status: number; body: unknown };
      return route.fulfill({ status: l.status, json: l.body });
    }
    await route.fulfill({ json: { ok: true, layers } });
  });
  await page.route("**/gerber-img/*.svg", (route) => route.fulfill({ contentType: "image/svg+xml", body: SVG }));
  return { calls };
}

// rc_led.kicad_pcb sits at 100,100 to 130,118 mm; the stub layers cover exactly the board.
const LAYERS = [
  { name: "F.Cu", url: "/gerber-img/f.svg", bounds: [100, 100, 130, 118] },
  { name: "B.Cu", url: "/gerber-img/b.svg", bounds: [100, 100, 130, 118] },
];

// Pixels on the PCB canvas that carry the stub layer's cyan (#0ff over the board background). The board's own
// colours (red copper, olive silk, grey ground) are never cyan, so only the overlay counts.
const layerPixels = (page: Page) => page.locator('[data-ws="pcb"] canvas').evaluate((c) => {
  const cv = c as HTMLCanvasElement;
  const d = cv.getContext("2d")!.getImageData(0, 0, cv.width, cv.height).data;
  let n = 0;
  for (let i = 0; i < d.length; i += 4) if (d[i + 1] > d[i] + 40 && d[i + 2] > d[i] + 40 && d[i + 3] > 0) n++;
  return n;
});

async function generate(page: Page): Promise<void> {
  await menu(page, "Fabrication output (Gerber, BOM, CPL)");
  await page.locator("#fab [data-generate]").click();
  await expect(page.locator("#fab .fab-state.done")).toBeVisible();
}

test("done job: Show over board closes the dialog, switches to PCB and shows the panel; toggle and Hide work", async ({ page }) => {
  const { calls } = await stub(page, LAYERS);
  await open(page, "sch");
  await generate(page);
  const btn = page.locator("#fab [data-layers]");
  await expect(btn).toHaveText("Show over board");
  await btn.click();
  await expect(page.locator("#fab")).toBeHidden();
  expect(calls).toHaveLength(1);
  await expect(page.locator('#views [data-view="pcb"]')).toHaveClass(/sel/);
  await expect(page.locator('[data-ws="pcb"]')).toBeVisible();
  const panel = page.getByLabel("Gerber overlay");
  await expect(panel).toBeVisible();
  await expect(panel.locator("input[type=checkbox]")).toHaveCount(2);
  const f = panel.getByLabel("F.Cu");
  const b = panel.getByLabel("B.Cu");
  // both layers cover the same area: drawn; unticking one dims it, unticking both clears it
  await expect.poll(() => layerPixels(page)).toBeGreaterThan(500);
  const both = await layerPixels(page);
  await f.click();
  await expect(f).not.toBeChecked();
  await b.click();
  await expect.poll(() => layerPixels(page)).toBeLessThan(both / 2);
  const none = await layerPixels(page);
  await f.click();
  await b.click();
  await expect(f).toBeChecked();
  await expect.poll(() => layerPixels(page)).toBeGreaterThan(none + 500);
  // showing again replaces the panel instead of stacking
  await page.locator("#menu-btn").click();
  await page.locator("#menu").getByRole("menuitem", { name: "Fabrication output (Gerber, BOM, CPL)" }).click();
  await expect(page.locator("#fab [data-layers]")).toBeVisible();
  await page.locator("#fab [data-layers]").click();
  await expect(page.locator(".gerber-panel")).toHaveCount(1);
  await expect.poll(() => layerPixels(page)).toBeGreaterThan(none + 500);
  await page.locator(".gerber-panel [data-hide]").click();
  await expect(page.locator(".gerber-panel")).toHaveCount(0);
  await expect.poll(() => layerPixels(page)).toBeLessThan(none + 50);
});

test("a job without layers shows the panel with a hint", async ({ page }) => {
  await stub(page, []);
  await open(page, "pcb");
  await generate(page);
  await page.locator("#fab [data-layers]").click();
  await expect(page.locator(".gerber-panel")).toContainText("No layers in this job");
  await expect(page.locator(".gerber-panel input")).toHaveCount(0);
});

test("a missing gerbonara keeps the dialog open with the message beside a working button", async ({ page }) => {
  await stub(page, { status: 500, body: { ok: false, reason: "gerbonara is not installed" } });
  await open(page, "sch");
  await generate(page);
  await page.locator("#fab [data-layers]").click();
  await expect(page.locator("#fab")).toBeVisible();
  await expect(page.locator("#fab .fab-layers-err")).toContainText("gerbonara is not installed");
  await expect(page.locator("#fab [data-layers]")).toBeVisible();
  await expect(page.locator("#fab [data-layers]")).not.toHaveAttribute("aria-disabled", "true");
  await expect(page.locator(".gerber-panel")).toHaveCount(0);
  await expect(page.locator('#views [data-view="sch"]')).toHaveClass(/sel/);
});
