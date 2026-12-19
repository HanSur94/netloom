// PCB editor: inspector, layers, move / rotate / flip footprints, router,
// vias, delete, undo, DRC.

import { click, drag, expect, footprint, lasso, mod, open, pcb, test, until } from "./helpers";

test("inspector summary lists footprints; clicking one selects it", async ({ page }) => {
  await open(page, "pcb");
  const insp = page.locator('[data-ws="pcb"] .inspector');
  await expect(insp).toContainText("4 footprints");
  await insp.locator(".link", { hasText: "R1" }).click();
  await expect(insp.locator("h2")).toHaveText("R1");
  await expect(insp).toContainText("R_0805_2012Metric");
  await page.locator("body").press("Escape");
  await expect(insp).toContainText("Click a footprint");
});

test("layers panel toggles visibility and picks the active copper layer", async ({ page }) => {
  await open(page, "pcb");
  const layers = page.locator('[data-ws="pcb"] .layers');
  const fcu = layers.locator('[data-layer="F.Cu"]');
  await fcu.locator("input").uncheck();
  await expect(layers.locator('[data-layer="F.Cu"] input')).not.toBeChecked();
  await layers.locator('[data-layer="F.Cu"] input').check();
  await layers.locator('[data-layer="B.Cu"] .ly-name').click();
  await expect(layers.locator('[data-layer="B.Cu"]')).toHaveClass(/active/);
  await page.locator("body").press("PageUp");
  await expect(layers.locator('[data-layer="F.Cu"]')).toHaveClass(/active/);
  await layers.locator('[data-layer="__ratsnest"] input').uncheck();
  await expect(layers.locator('[data-layer="__ratsnest"] input')).not.toBeChecked();
});

test("layers panel uses friendly names, group headings and an active badge", async ({ page }) => {
  await open(page, "pcb");
  const layers = page.locator('[data-ws="pcb"] .layers');
  const fcu = layers.locator('[data-layer="F.Cu"]');
  await expect(fcu).toContainText("Front copper");
  await expect(fcu.locator(".ly-kicad")).toHaveText("F.Cu");
  await expect(fcu).toHaveAttribute("title", /.+/);
  const desc = await fcu.getAttribute("aria-describedby");
  expect(desc).toBeTruthy();
  await expect(page.locator(`[id="${desc}"]`)).not.toBeEmpty();
  await expect(layers.locator('[data-layer="__ratsnest"]')).toContainText("Unrouted connections");
  const groups = await layers.locator(".ly-group").allTextContents();
  const order = ["Copper", "Front side", "Back side", "Board", "Notes and helpers"];
  expect(groups).toEqual(order.filter((g) => groups.includes(g)));
  expect(groups).toContain("Copper");
  await expect(layers.locator(".ly-head")).toHaveAttribute("title", /active copper layer/);
  await expect(layers.locator(".ly-badge")).toHaveCount(1);
  await expect(fcu.locator(".ly-badge")).toHaveText("active");
  await layers.locator('[data-layer="B.Cu"] .ly-name').click();
  await expect(layers.locator('[data-layer="B.Cu"] .ly-badge')).toHaveText("active");
  await expect(layers.locator(".ly-badge")).toHaveCount(1);
});

test("drag, rotate and flip a footprint; undo all of it", async ({ page }) => {
  await open(page, "pcb");
  const c1 = footprint(await pcb(page), "C1");
  await drag(page, "pcb", c1.at, [c1.at[0] + 5, c1.at[1] + 2]);
  await until(() => pcb(page).then((d) => footprint(d, "C1")), (f) => f.at[0] !== c1.at[0], "C1 moved");
  await expect(page.locator('[data-ws="pcb"] .inspector h2')).toHaveText("C1");
  await page.locator("body").press("r");
  await until(() => pcb(page).then((d) => footprint(d, "C1")), (f) => f.rot === 90, "C1 rotated");
  await page.locator("body").press("f");
  await until(() => pcb(page).then((d) => footprint(d, "C1")), (f) => f.side === "B", "C1 flipped");
  for (let i = 0; i < 3; i++) await page.locator("body").press(`${mod}+z`);
  const back = await until(() => pcb(page).then((d) => footprint(d, "C1")), (f) => f.side === "F" && f.rot === 0 && f.at[0] === c1.at[0], "C1 restored");
  expect(back.at).toEqual(c1.at);
});

test("router lays a track from a pad, Delete removes it; via tool drops a via", async ({ page }) => {
  await open(page, "pcb");
  const doc = await pcb(page);
  const d1 = footprint(doc, "D1");
  const pad = d1.pads.find((p: { number: string }) => p.number === "2");
  await page.locator("body").press("x");
  await expect(page.locator('[data-ws="pcb"] [data-tool="route"]')).toHaveClass(/sel/);
  await click(page, "pcb", pad.at);
  await expect(page.locator("#st-hint")).toContainText("routing LED_A");
  // free corridor between the GND walls at x=110.06 and x=113.95 — the old
  // [118,*] route crosses GND copper and the server correctly refuses it
  // since phase 4 (see the refusal test below)
  await click(page, "pcb", [111.9375, 115]);
  await click(page, "pcb", [112.5, 115]);
  await page.locator("body").press("Enter");
  const routed = await until(() => pcb(page), (d) => d.tracks.length > doc.tracks.length, "track added");
  const added = routed.tracks.filter((t: { uuid: string }) => !doc.tracks.some((o: { uuid: string }) => o.uuid === t.uuid));
  expect(added.every((t: { net: string; layer: string }) => t.net === "LED_A" && t.layer === "F.Cu")).toBe(true);
  // select the last leg and delete it
  await page.locator("body").press("Escape");
  await page.locator("body").press("Escape");
  await click(page, "pcb", [112.2, 115]);
  await expect(page.locator('[data-ws="pcb"] .inspector h2')).toHaveText("Track");
  await page.locator("body").press("Backspace");
  await until(() => pcb(page), (d) => d.tracks.length === routed.tracks.length - 1, "track deleted");
  // via
  await page.locator('[data-ws="pcb"] [data-tool="via"]').click();
  await click(page, "pcb", [124, 114]);
  await until(() => pcb(page), (d) => d.vias.length === doc.vias.length + 1, "via added");
  await page.locator("body").press("Escape");
  for (let i = 0; i < 3; i++) await page.locator('[data-ws="pcb"] [data-act="undo"]').click();
  await until(() => pcb(page), (d) => d.tracks.length === doc.tracks.length && d.vias.length === doc.vias.length, "undo all");
});

test("router refuses copper that violates clearance (phase 4)", async ({ page }) => {
  await open(page, "pcb");
  const doc = await pcb(page);
  const d1 = footprint(doc, "D1");
  const pad = d1.pads.find((p: { number: string }) => p.number === "2");
  await page.locator("body").press("x");
  await click(page, "pcb", pad.at);
  // this route crosses the GND vertical at x=113.95 — the server must refuse
  await click(page, "pcb", [118, 113]);
  await click(page, "pcb", [118, 110]);
  await page.locator("body").press("Enter");
  await page.waitForTimeout(800);
  const after = await pcb(page);
  expect(after.tracks.length).toBe(doc.tracks.length);
  await page.locator("body").press("Escape");
});

test("DRC runs through kicad-cli", async ({ page }) => {
  await open(page, "pcb");
  await page.locator('[data-ws="pcb"] [data-act="drc"]').click();
  const panel = page.locator('#bottom .checks[data-for="pcb"]');
  await expect(panel).toContainText(/errors, \d+ warnings/, { timeout: 90_000 });
  await expect(page.locator('#bottom [data-bottom="checks"]')).toHaveAttribute("aria-selected", "true"); // the run opens the Checks tab
  // the results belong to the board: the schematic shows its own
  await page.locator('#views [data-view="sch"]').click();
  await expect(panel).toBeHidden();
  await expect(page.locator('#bottom [data-pane="checks"]')).toContainText("Run ERC");
  await page.locator('#views [data-view="pcb"]').click();
  await expect(panel).toBeVisible();
  await page.locator("#bottom [data-bottom-close]").click();
  await expect(page.locator("#bottom")).toBeHidden();
});

test("shape tool draws a rectangle through the UI; undo removes it", async ({ page }) => {
  await open(page, "pcb");
  const before = await pcb(page);
  await page.locator('[data-ws="pcb"] [data-shape="rect"]').click();
  await expect(page.locator('[data-ws="pcb"] [data-shape="rect"]')).toHaveClass(/sel/);
  await click(page, "pcb", [100.5, 116]);
  await click(page, "pcb", [103, 117]);
  await until(() => pcb(page).then((d) => d.graphics.length), (n) => n === before.graphics.length + 1, "rect added");
  const added = (await pcb(page)).graphics.at(-1) as { layer: string; pts?: number[][] };
  expect(added.layer).toBe("F.Cu");
  await page.locator("body").press("Escape");
  // the drawn rectangle is selectable and shows its own inspector entry
  await click(page, "pcb", [101.75, 116]);   // the rect's top edge, free of parts
  const insp = page.locator('[data-ws="pcb"] .inspector');
  await expect(insp.locator("h2")).not.toHaveText("Zone");
  await expect(insp).toContainText("F.Cu");
  await page.locator("body").press(`${mod}+z`);
  await until(() => pcb(page).then((d) => d.graphics.length), (n) => n === before.graphics.length, "rect undone");
});

test("keep-out tool draws a rule area with track flags", async ({ page }) => {
  await open(page, "pcb");
  const before = await pcb(page);
  await page.locator('[data-ws="pcb"] [data-shape="keepout"]').click();
  await click(page, "pcb", [120, 104]);
  await click(page, "pcb", [124, 104]);
  await click(page, "pcb", [124, 107]);
  await click(page, "pcb", [120, 107]);
  await page.locator("body").press("Enter");
  await until(() => pcb(page).then((d) => d.zones.length), (n) => n === before.zones.length + 1, "keep-out added");
  const ko = (await pcb(page)).zones.at(-1) as { keepout: boolean; flags?: Record<string, boolean>; layers: string[] };
  expect(ko.keepout).toBe(true);
  expect(ko.flags?.tracks).toBe(true);
  expect(ko.layers).toContain("B.Cu");
  await page.locator("body").press(`${mod}+z`);
  await until(() => pcb(page).then((d) => d.zones.length), (n) => n === before.zones.length, "keep-out undone");
});

test("refill button runs kicad-cli and reports fills + DRC", async ({ page }) => {
  await open(page, "pcb");
  await page.locator('[data-ws="pcb"] [data-act="refill"]').click();
  await expect(page.locator("#st-hint")).toContainText("refilled:", { timeout: 60_000 });
  await expect(page.locator("#st-hint")).toContainText("backup");
});

test("mounting holes: a refusal keeps the board and shows the reason; a placement is four holes and one undo", async ({ page }) => {
  await open(page, "pcb");
  const pop = page.locator('[data-ws="pcb"] .holes-pop');
  await page.locator('[data-ws="pcb"] [data-act="mounting-holes"]').click();
  await expect(pop.locator("option")).toHaveText(["2.2 mm, M2", "2.7 mm, M2.5", "3.2 mm, M3"]);
  await expect(pop.locator("[data-opt=inset]")).toHaveValue("4");
  const before = await pcb(page);
  // J1 sits in a corner of the sample board: nothing is placed, and the panel says which corner and part
  await pop.locator("[data-opt=size]").selectOption("M2");
  await pop.locator("[data-place]").click();
  await expect(pop.locator(".ho-out")).toHaveText(/^Not placed: the (top|bottom)-(left|right) hole would overlap \S+\. The board is unchanged\.$/);
  expect((await pcb(page)).footprints.length).toBe(before.footprints.length);
  // a distance out of range never reaches the server
  await pop.locator("[data-opt=inset]").fill("40");
  await pop.locator("[data-place]").click();
  await expect(pop.locator(".ho-out")).toContainText("2 to 20 mm");
  await pop.locator("[data-opt=inset]").fill("4");

  // clear the corners (J1 and the tracks around it), then place the holes
  const j1 = footprint(before, "J1");
  const post = (commands: object[]) => page.request.post("/api/v1/pcb/commands", { data: { file: "rc_led.kicad_pcb", commands } });
  expect((await post([{ op: "delete", uuids: [j1.uuid, ...before.tracks.map((t: any) => t.uuid)] }])).ok()).toBe(true);
  await pop.locator("[data-opt=size]").selectOption("M3");
  await pop.locator("[data-place]").click();
  await expect(pop).toBeHidden();
  await until(() => pcb(page).then((d) => d.footprints.length), (n) => n === before.footprints.length - 1 + 4, "four holes");
  const added = (await pcb(page)).footprints.filter((f: any) => !before.footprints.some((b: any) => b.uuid === f.uuid));
  expect(added.map((f: any) => f.lib)).toEqual(Array(4).fill("MountingHole:MountingHole_3.2mm_M3"));
  await expect(page.locator("#st-hint")).toContainText("4 mounting holes");
  await page.locator('[data-ws="pcb"] [data-act="undo"]').click();
  await until(() => pcb(page).then((d) => d.footprints.length), (n) => n === before.footprints.length - 1, "holes undone");
  expect((await post([{ op: "undo" }])).ok()).toBe(true);   // leave the shared sample as it was
});

test("Alt-drag lasso selects footprints by centre, Shift adds, an empty loop clears", async ({ page }) => {
  await open(page, "pcb");
  const doc = await pcb(page);
  const centre = (ref: string): [number, number] => {
    const f = footprint(doc, ref);
    const b = f.courtyard ?? f.bbox;
    return [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2];
  };
  const [r1, c1, d1] = [centre("R1"), centre("C1"), centre("D1")];
  const m = 1.5;
  const x0 = Math.min(r1[0], c1[0]) - m;
  const x1 = Math.max(r1[0], c1[0]) + m;
  const y0 = Math.min(r1[1], c1[1]) - m;
  const y1 = Math.max(r1[1], c1[1]) + m;
  // the loop must leave D1's centre outside, or the test proves nothing
  expect(d1[0] < x0 || d1[0] > x1 || d1[1] < y0 || d1[1] > y1).toBe(true);
  const panel = page.locator('[data-ws="pcb"] .inspector');
  await lasso(page, "pcb", [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]);
  await expect(panel.locator("h2")).toHaveText(/\d+ items/);
  await expect(panel).toContainText("R1");
  await expect(panel).toContainText("C1");
  await expect(panel).not.toContainText("D1");
  // the gesture only selects: nothing moved
  expect(footprint(await pcb(page), "R1").at).toEqual(footprint(doc, "R1").at);
  // Shift + Alt adds D1
  await lasso(page, "pcb", [[d1[0] - m, d1[1] - m], [d1[0] + m, d1[1] - m], [d1[0] + m, d1[1] + m], [d1[0] - m, d1[1] + m]], { shift: true });
  await expect(panel).toContainText("D1");
  await expect(panel).toContainText("R1");
  // a loop over empty board clears the selection
  const b = doc.outline_bbox ?? doc.bbox;
  await lasso(page, "pcb", [[b[0] + 0.2, b[1] + 0.2], [b[0] + 1.2, b[1] + 0.2], [b[0] + 1.2, b[1] + 1.2], [b[0] + 0.2, b[1] + 1.2]]);
  await expect(panel).toContainText("Click a footprint");
});
