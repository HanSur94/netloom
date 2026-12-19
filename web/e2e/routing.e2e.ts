import { click, drag, expect, open, pcb, test, until } from "./helpers";

test("router picks up the net-class width and the width preset", async ({ page }) => {
  await open(page, "pcb");
  const doc = await pcb(page);
  const d1 = doc.footprints.find((f: { ref: string }) => f.ref === "D1")!;
  const pad = d1.pads.find((p: { number: string }) => p.number === "2");
  await page.locator("body").press("x");
  await click(page, "pcb", pad.at);
  await expect(page.locator("#st-hint")).toContainText("routing LED_A");
  await expect(page.locator("#st-hint")).toContainText("Default");
  await page.locator("body").press("Escape");
  await page.locator("#pcb-width").fill("0.5");
  await page.locator("#pcb-width").dispatchEvent("change");
  await page.locator("body").press("x");
  await click(page, "pcb", pad.at);
  await expect(page.locator("#st-hint")).toContainText("0.5 mm");
  await page.locator("body").press("Escape");
  await page.locator("body").press("Escape");
});

test("D toggles connected drag: neighbours stay attached", async ({ page }) => {
  await open(page, "pcb");
  const doc = await pcb(page);
  const seg = doc.tracks.find((t: { a: number[]; b: number[] }) =>
    Math.abs(t.b[1] - t.a[1]) < 0.01 && Math.abs(t.b[0] - t.a[0]) > 1,
  )!;
  const neighbour = doc.tracks.find((t: { a: number[]; b: number[]; uuid: string }) =>
    t.uuid !== seg.uuid &&
    [t.a, t.b].some((p) => [seg.a, seg.b].some((q) => Math.abs(p[0] - q[0]) < 0.01 && Math.abs(p[1] - q[1]) < 0.01)),
  );
  const mid: [number, number] = [(seg.a[0] + seg.b[0]) / 2, (seg.a[1] + seg.b[1]) / 2];
  await click(page, "pcb", mid);
  await expect(page.locator('[data-ws="pcb"] .inspector h2')).toHaveText("Track");
  await page.locator("body").press("d");
  await expect(page.locator("#st-hint")).toContainText("connected track drag");
  await drag(page, "pcb", mid, [mid[0], mid[1] + 1.5]);
  const after = await until(() => pcb(page), (d) => {
    const t = d.tracks.find((x: { uuid: string }) => x.uuid === seg.uuid);
    return t && Math.abs(t.b[1] - seg.b[1]) > 0.1;
  }, "track dragged");
  const moved = after.tracks.find((t: { uuid: string }) => t.uuid === seg.uuid)!;
  // horizontal segment: perpendicular delta applied, x unchanged
  expect(moved.a[1]).toBeCloseTo(seg.a[1] + 1.5, 3);
  expect(moved.a[0]).toBeCloseTo(seg.a[0], 3);
  if (neighbour) {
    const movedN = after.tracks.find((t: { uuid: string }) => t.uuid === neighbour.uuid)!;
    const stillShared = [movedN.a, movedN.b].some((p) =>
      [moved.a, moved.b].some((q) => Math.abs(p[0] - q[0]) < 0.01 && Math.abs(p[1] - q[1]) < 0.01));
    expect(stillShared).toBe(true);
  }
});

test("preview values equal the server's rules table", async ({ page }) => {
  await open(page, "pcb");
  const doc = await pcb(page);
  const rules = doc.rules;
  expect(rules).toBeTruthy();
  const d1 = doc.footprints.find((f: { ref: string }) => f.ref === "D1")!;
  const pad = d1.pads.find((p: { number: string }) => p.number === "2");
  await page.locator("body").press("x");
  await click(page, "pcb", pad.at);
  const hint = await page.locator("#st-hint").innerText();
  await page.locator("body").press("Escape");
  // hint: "routing LED_A, <width> mm, <class>, clearance <clearance> mm"
  const m = hint.match(/routing ([^\s,]+), ([\d.]+) mm, ([^\s,]+), clearance ([\d.]+) mm/);
  expect(m, `hint format: ${hint}`).toBeTruthy();
  const table = rules.by_net_layer[m![1]]?.["F.Cu"] ?? rules.defaults;
  expect(Number(m![2])).toBeCloseTo(table.track_width, 6);
  expect(Number(m![4])).toBeCloseTo(table.clearance, 6);
  expect(m![3]).toBe(table.class);
  // approx flag must be false for a fixture with no dropped rules
  expect(rules.approx).toBe(false);
});
