import { click, expect, open, pcb, test } from "./helpers";

test("probe: keep-out route refusal path", async ({ page }) => {
  await open(page, "pcb");
  await page.locator('[data-ws="pcb"] [data-shape="keepout"]').click();
  for (const p of [[110, 111], [113, 111], [113, 114], [110, 114]]) await click(page, "pcb", p as [number, number]);
  await page.locator("body").press("Enter");
  const z = await pcb(page);
  console.log("ZONES:", JSON.stringify(z.zones.map((x: { keepout: boolean; layers: string[]; flags?: unknown }) => ({ ko: x.keepout, layers: x.layers, flags: x.flags }))));
  console.log("HINT after draw:", await page.locator("#st-hint").textContent());
  await page.locator("body").press("Escape");
  await page.locator("body").press("x");
  console.log("TOOL sel:", await page.locator('[data-ws="pcb"] [data-tool].sel').textContent().catch(() => "none"));
  console.log("HINT after x:", await page.locator("#st-hint").textContent());
  await click(page, "pcb", [110.5, 112.5]);
  console.log("HINT after start click:", await page.locator("#st-hint").textContent());
  const tracks1 = (await pcb(page)).tracks.length;
  await click(page, "pcb", [112.5, 112.5]);
  console.log("HINT after end click:", await page.locator("#st-hint").textContent());
  await page.locator("body").press("Enter");
  await page.waitForTimeout(1500);
  const after = await pcb(page);
  console.log("HINT after enter:", await page.locator("#st-hint").textContent());
  console.log("TRACKS:", tracks1, "->", after.tracks.length);
  expect(true).toBe(true);
});
