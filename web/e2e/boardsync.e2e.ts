// Schematic → board: Update PCB from Schematic (F8), the footprint browser,
// the DRC's schematic-parity hint, and cross-probing between the editors.

import { click, expect, footprint, mod, open, pcb, sch, symbol, test, until } from "./helpers";

const center = (b: number[]): [number, number] => [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2];
const r1Footprint = async (page: import("@playwright/test").Page) =>
  (symbol(await sch(page), "R1").fields as { name: string; text: string }[]).find((f) => f.name === "Footprint")!.text;

test("F8: assign a footprint in the browser, update the board, undo both", async ({ page }) => {
  await open(page, "sch");
  await page.locator("body").press("F8");
  const dlg = page.locator("#board-sync");
  await expect(dlg).toBeVisible();
  await expect(dlg.locator(".bs-summary")).toContainText("changes to the board");
  await expect(dlg.locator(".bs-update li", { hasText: "R1: footprint id" })).toBeVisible();
  await dlg.locator(".bs-assign summary").click();
  await dlg.locator('[title="Choose a footprint for R1"]').click();

  const fpb = page.locator("#fp-browser");
  await expect(fpb).toBeVisible();
  // CvPcb's narrowing: the symbol's filter (R_*) and pin count, current footprint picked
  await expect(fpb.locator(".fpb-filt")).toContainText("R_*");
  await expect(fpb.locator(".fpb-row.sel")).toContainText("R_0805_2012Metric");
  await expect(fpb.locator(".fpb-svg svg polygon").first()).toBeVisible(); // the footprint is drawn
  await fpb.locator(".fpb-q").fill("1206");
  await expect(fpb.locator(".fpb-row.sel")).toContainText("R_1206_3216Metric");
  await fpb.locator(".fpb-q").press("Enter");
  await expect(fpb).toBeHidden();
  await until(() => r1Footprint(page), (f) => f === "Resistor_SMD:R_1206_3216Metric", "the schematic got the footprint");
  await expect(dlg.locator(".bs-replace li", { hasText: "R1" })).toBeVisible();

  const before = footprint(await pcb(page), "R1");
  // the groups are a review: Update PCB stays disabled until each shown group is ticked
  const apply = dlg.locator("[data-apply]");
  const ticks = dlg.locator("[data-tick]");
  const shown = await ticks.count();
  expect(shown).toBeGreaterThan(0);
  await expect(apply).toBeDisabled();
  for (let i = 0; i < shown - 1; i++) await ticks.nth(i).check();
  if (shown > 1) await expect(apply).toBeDisabled();
  await ticks.nth(shown - 1).check();
  await expect(apply).toBeEnabled();
  await ticks.nth(0).uncheck();
  await expect(apply).toBeDisabled();
  await ticks.nth(0).check();
  // a refresh keeps the tick of a group that is still there
  await dlg.locator('[data-opt="delete_extra"]').uncheck();
  await expect(dlg.locator(".bs-update [data-tick]")).toBeChecked();
  await dlg.locator('[data-opt="delete_extra"]').check();
  await expect(apply).toBeEnabled();
  await apply.click();
  await expect(dlg).toBeHidden();
  await expect(page.locator('#views [data-view="pcb"]')).toHaveClass(/sel/);
  await expect(page.locator("#st-hint")).toContainText("PCB updated from schematic");
  const after = await until(() => pcb(page).then((d) => footprint(d, "R1")), (f) => f.lib === "Resistor_SMD:R_1206_3216Metric", "R1 replaced");
  expect(after.uuid).toBe(before.uuid); // replaced in place
  expect(after.at).toEqual(before.at);

  await page.locator("body").press(`${mod}+z`); // one undo step for the whole update
  await until(() => pcb(page).then((d) => footprint(d, "R1")), (f) => f.lib === before.lib, "undo restores the board");
  await page.request.post("/api/v1/sch/commands", { data: { file: "rc_led.kicad_sch", commands: [{ op: "undo" }] } });
  await until(() => r1Footprint(page), (f) => f === "Resistor_SMD:R_0805_2012Metric", "undo restores the schematic");
});

test("the board DRC reports schematic differences and offers Update PCB", async ({ page }) => {
  await open(page, "pcb");
  await page.locator('[data-ws="pcb"] [data-act="drc"]').click();
  const parity = page.locator('#bottom .checks[data-for="pcb"] .ck-parity');
  await expect(parity).toContainText("from the schematic", { timeout: 30_000 });
  await parity.locator("[data-parity]").click();
  await expect(page.locator("#board-sync")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.locator("#board-sync")).toBeHidden();
});

test("selecting a part in one editor selects it in the other", async ({ page }) => {
  await open(page, "sch");
  const c1 = symbol(await sch(page), "C1");
  await click(page, "sch", center(c1.bbox));
  await page.locator("body").press("2");
  await expect(page.locator('[data-ws="pcb"] .inspector h2')).toHaveText("C1");

  const d1 = footprint(await pcb(page), "D1");
  await click(page, "pcb", d1.at);
  await expect(page.locator('[data-ws="pcb"] .inspector h2')).toHaveText("D1");
  await page.locator("body").press("1");
  await expect(page.locator('[data-ws="sch"] .inspector h2')).toHaveText("D1");

  // the explicit way back: Show in PCB / Show in schematic
  await page.locator('[data-ws="sch"] .inspector [data-show-board]').click();
  await expect(page.locator('#views [data-view="pcb"]')).toHaveClass(/sel/);
  await expect(page.locator('[data-ws="pcb"] .inspector h2')).toHaveText("D1");
  await page.locator('[data-ws="pcb"] .inspector [data-show-sch]').click();
  await expect(page.locator('#views [data-view="sch"]')).toHaveClass(/sel/);
});

test("the schematic inspector's … opens the footprint browser for that part", async ({ page }) => {
  await open(page, "sch");
  const c1 = symbol(await sch(page), "C1");
  await click(page, "sch", center(c1.bbox));
  await page.locator('[data-ws="sch"] .inspector [data-browse-fp]').click();
  const fpb = page.locator("#fp-browser");
  await expect(fpb.locator(".fpb-for")).toHaveText("C1, 100n");
  await expect(fpb.locator(".fpb-row.sel")).toContainText("C_0805_2012Metric");
  await page.keyboard.press("Escape");
  await expect(fpb).toBeHidden();
  expect((symbol(await sch(page), "C1").fields as { name: string; text: string }[]).find((f) => f.name === "Footprint")!.text)
    .toBe("Capacitor_SMD:C_0805_2012Metric"); // cancel changes nothing
});
