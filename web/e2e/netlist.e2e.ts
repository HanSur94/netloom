// Netlist export from the command menu. The netlist route is answered by
// stubs (no kicad-cli): one success with a file name, one error.

import { expect, open, test } from "./helpers";

const NAMES = ["Export netlist (KiCad)", "Export netlist (SPICE)", "Export netlist (KiCad XML)"];
const FORMATS = ["kicadsexpr", "spice", "kicadxml"];
const EXTS = ["net", "cir", "xml"];

const entry = async (page: import("@playwright/test").Page, name: string) => {
  await page.locator("#menu-btn").click();
  return page.locator("#menu").getByRole("menuitem", { name });
};

test("the command menu lists the three netlist exports next to the 3D ones", async ({ page }) => {
  await open(page, "sch");
  await page.locator("#menu-btn").click();
  for (const n of [...NAMES, "Export board as 3D (STEP)", "Export board as 3D (VRML)"]) {
    const item = page.locator("#menu").getByRole("menuitem", { name: n });
    await expect(item).toBeVisible();
    await expect(item).toBeEnabled();
  }
});

test("each entry downloads the file under the server's name and stays in the view", async ({ page }) => {
  await open(page, "sch");
  const seen: string[] = [];
  await page.route("**/api/v1/sch/netlist*", async (route) => {
    const u = new URL(route.request().url());
    const fmt = u.searchParams.get("format") ?? "";
    seen.push(fmt);
    expect(u.searchParams.get("file")).toMatch(/\.kicad_sch$/);
    await route.fulfill({ body: "(export)", headers: { "Content-Disposition": `attachment; filename="power.${EXTS[FORMATS.indexOf(fmt)]}"`, "Content-Type": "application/octet-stream" } });
  });
  for (let i = 0; i < NAMES.length; i++) {
    const dl = page.waitForEvent("download");
    await (await entry(page, NAMES[i])).click();
    expect((await dl).suggestedFilename()).toBe(`power.${EXTS[i]}`);
  }
  expect(seen).toEqual(FORMATS);
  await expect(page.locator('#views [data-view="sch"]')).toHaveClass(/sel/);
});

test("an error response shows a toast and a red Log line, and downloads nothing", async ({ page }) => {
  await open(page, "pcb");
  const msg = "kicad-cli is not installed";
  await page.route("**/api/v1/sch/netlist*", (route) => route.fulfill({ status: 503, json: { ok: false, reason: msg } }));
  let downloads = 0;
  page.on("download", () => (downloads += 1));
  await (await entry(page, NAMES[1])).click();
  await expect(page.locator("#toast")).toContainText(msg);
  await expect(page.locator("#toast")).toHaveClass(/bad/);
  await page.locator("#menu-btn").click();
  await page.locator("#menu").getByRole("menuitem", { name: "Log" }).click();
  await expect(page.locator(".log-row.bad").filter({ hasText: msg })).toBeVisible();
  await expect(page.locator('#views [data-view="pcb"]')).toHaveClass(/sel/);
  expect(downloads).toBe(0);
});
