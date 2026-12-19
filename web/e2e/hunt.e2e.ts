// Exploratory hunt for phase-5 defects (temporary; findings feed the EGM bug pass).
import { click, expect, footprint, open, pcb, test, until } from "./helpers";

test("phase-5 hunt: zone net, keep-out block, text, refill leaves the editor usable", async ({ page }) => {
  test.setTimeout(180_000);
  const t = (label: string) => console.log(`[${(Date.now() - t0) / 1000}s] ${label}`);
  const t0 = Date.now();
  await open(page, "pcb");
  const doc = await pcb(page);
  const d1 = footprint(doc, "D1");
  const pad = d1.pads.find((p: { net: string }) => p.net === "LED_A") || d1.pads[0];

  // 1. zone: select a pad first so the zone inherits its net
  await click(page, "pcb", pad.at);
  await expect(page.locator('[data-ws="pcb"] .inspector h2')).toContainText("D1");
  const zones0 = (await pcb(page)).zones.length;
  await page.locator('[data-ws="pcb"] [data-shape="zone"]').click();
  for (const p of [[118, 105], [121, 105], [121, 108], [118, 108]]) await click(page, "pcb", p as [number, number]);
  await page.locator("body").press("Enter");
  const zones1 = await until(() => pcb(page).then((d) => d.zones.length), (n) => n > zones0, "zone added");
  const zone = (await pcb(page)).zones.at(-1) as { net: string; keepout: boolean; layers: string[] };
  expect(zone.keepout).toBe(false);
  expect(zone.net, "a zone drawn after selecting a pad should carry its net").toBe(pad.net);

  // 2. keep-out: draw one, then try to route through it
  await page.locator('[data-ws="pcb"] [data-shape="keepout"]').click();
  for (const p of [[126, 115], [129, 115], [129, 117], [126, 117]]) await click(page, "pcb", p as [number, number]);
  await page.locator("body").press("Enter");
  await until(() => pcb(page).then((d) => d.zones.length), (n) => n > zones1, "keep-out added");
  await page.locator("body").press("Escape");
  await page.locator("body").press("x");
  const tracksBefore = (await pcb(page)).tracks.length;
  await click(page, "pcb", [125.5, 116]);
  await click(page, "pcb", [129.5, 116]);
  await expect(page.locator("#st-hint")).toContainText(/refused: keep-out .* forbids track/, { timeout: 10_000 });
  await page.locator("body").press("Enter");
  expect((await pcb(page)).tracks.length, "no track may land inside a keep-out").toBe(tracksBefore);
  // and a via inside the same keep-out is refused in the preview too
  const viasBefore = (await pcb(page)).vias.length;
  await page.locator("body").press("x");
  await page.locator("body").press("v");
  await click(page, "pcb", [127.5, 116]);
  await expect(page.locator("#st-hint")).toContainText(/forbids via/, { timeout: 10_000 });
  expect((await pcb(page)).vias.length).toBe(viasBefore);
  await page.locator("body").press("Escape");

  // 3. text tool (native prompt)
  page.on("dialog", (d) => void d.accept("REV B"));
  const g0 = (await pcb(page)).texts.length;
  await page.locator('[data-ws="pcb"] [data-shape="text"]').click();
  await click(page, "pcb", [122, 116]);
  await until(() => pcb(page).then((d) => d.texts.length), (n) => n > g0, "text added");
  expect((await pcb(page)).texts.at(-1)?.text).toBe("REV B");

  // 4. refill: the drawn zone must get a fill, then undo is barred
  await page.locator('[data-ws="pcb"] [data-act="refill"]').click();
  await expect(page.locator("#st-hint")).toContainText("refilled:", { timeout: 60_000 });
  const filled = (await pcb(page)).zones.find((z: { net: string; fills: unknown[] }) => z.net === pad.net);
  expect(filled?.fills.length, "refill should fill the drawn zone").toBeGreaterThan(0);
  // regression: refill must NOT open the F8 "Update PCB from schematic" dialog
  await expect(page.locator("#board-sync")).toBeHidden();
  await page.locator('[data-ws="pcb"] [data-tool="select"]').click();
  t("refill asserted, editor not blocked");

  // 5. inspector on the keep-out
  t("refill done");
  await click(page, "pcb", [127.5, 116]);
  await expect(page.locator('[data-ws="pcb"] .inspector')).toContainText(/Keep-out/i);
  await expect(page.locator('[data-ws="pcb"] .inspector')).toContainText(/tracks/i);
});
