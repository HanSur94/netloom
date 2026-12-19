// Parity phase 1 through the UI: box selection (window / crossing), moving
// a selection, rotate / mirror, copy / paste / duplicate, properties, lock.
// Results are read back from the API documents.

import { at, expect, footprint, lasso, mod, open, pcb, sch, symbol, test, until } from "./helpers";

type Sym = { uuid: string; ref: string; at: [number, number]; rot: number; mirror: string | null; bbox: number[]; dnp: boolean };

async function boxSelect(page: import("@playwright/test").Page, ws: "sch" | "pcb", a: [number, number], b: [number, number]) {
  const p = await at(page, ws, a);
  const q = await at(page, ws, b);
  await page.mouse.move(p[0], p[1]);
  await page.mouse.down();
  await page.mouse.move(q[0], q[1], { steps: 8 });
  await page.mouse.up();
}

test("schematic: window box selects, the selection moves together, mirror and rotate it", async ({ page }) => {
  await open(page, "sch");
  const doc = await sch(page);
  const xs = doc.symbols.flatMap((s: Sym) => [s.bbox[0], s.bbox[2]]);
  const ys = doc.symbols.flatMap((s: Sym) => [s.bbox[1], s.bbox[3]]);
  // zoom out so the whole drawing plus a margin is on screen
  const canvas = (await page.locator('[data-ws="sch"] canvas').boundingBox())!;
  await page.mouse.move(canvas.x + canvas.width / 2, canvas.y + canvas.height / 2);
  await page.mouse.wheel(0, 700);
  await boxSelect(page, "sch", [Math.min(...xs) - 5, Math.min(...ys) - 5], [Math.max(...xs) + 5, Math.max(...ys) + 5]);
  const panel = page.locator('[data-ws="sch"] .inspector');
  await expect(panel.locator("h2")).toHaveText(/\d+ items/);
  const count = Number((await panel.locator("h2").textContent())!.split(" ")[0]);
  expect(count).toBeGreaterThan(doc.symbols.length);
  // drag one selected part: everything follows
  const r1: Sym = symbol(doc, "R1");
  const c1: Sym = symbol(doc, "C1");
  const from = await at(page, "sch", [(r1.bbox[0] + r1.bbox[2]) / 2, (r1.bbox[1] + r1.bbox[3]) / 2]);
  const to = await at(page, "sch", [(r1.bbox[0] + r1.bbox[2]) / 2 + 10.16, (r1.bbox[1] + r1.bbox[3]) / 2]);
  await page.mouse.move(from[0], from[1]);
  await page.mouse.down();
  await page.mouse.move(to[0], to[1], { steps: 8 });
  await page.mouse.up();
  const moved = await until(() => sch(page), (d) => symbol(d, "R1").at[0] === r1.at[0] + 10.16, "R1 moved");
  expect(symbol(moved, "C1").at).toEqual([c1.at[0] + 10.16, c1.at[1]]);
  expect(moved.wires.length).toBe(doc.wires.length);
  // Y mirrors the selection left-right; ⌘Z brings it back
  await page.locator("body").press("y");
  await until(() => sch(page), (d) => symbol(d, "R1").mirror === "y" || symbol(d, "R1").at[0] !== symbol(moved, "R1").at[0], "mirrored");
  await page.locator("body").press(`${mod}+z`);
  await until(() => sch(page), (d) => symbol(d, "R1").at[0] === symbol(moved, "R1").at[0] && symbol(d, "R1").mirror === null, "unmirrored");
  // bulk rotate from the panel, then undo everything
  await panel.locator('[data-bulk="rotate"]').click();
  await until(() => sch(page), (d) => symbol(d, "R1").rot !== r1.rot, "rotated");
  await page.locator("body").press(`${mod}+z`);
  await page.locator("body").press(`${mod}+z`);
  await until(() => sch(page), (d) => symbol(d, "R1").at[0] === r1.at[0] && symbol(d, "R1").rot === r1.rot, "back to the start");
  await page.locator("body").press("Escape");
  await expect(panel).toContainText("Click a part");
});

test("schematic: shift-click builds a selection; copy / paste and duplicate get fresh references", async ({ page }) => {
  await open(page, "sch");
  const doc = await sch(page);
  const r1: Sym = symbol(doc, "R1");
  const c1: Sym = symbol(doc, "C1");
  const centre = (s: Sym): [number, number] => [(s.bbox[0] + s.bbox[2]) / 2, (s.bbox[1] + s.bbox[3]) / 2];
  const canvas = (await page.locator('[data-ws="sch"] canvas').boundingBox())!;
  await page.mouse.move(canvas.x + canvas.width / 2, canvas.y + canvas.height / 2);
  await page.mouse.wheel(0, 900); // room below the drawing for the paste
  const p = await at(page, "sch", centre(r1));
  await page.mouse.click(p[0], p[1]);
  const q = await at(page, "sch", centre(c1));
  await page.keyboard.down("Shift");
  await page.mouse.click(q[0], q[1]);
  await page.keyboard.up("Shift");
  await expect(page.locator('[data-ws="sch"] .inspector h2')).toHaveText("2 items");
  // ⌘C, move the mouse, ⌘V: pasted at the cursor with R2 / C2
  await page.locator("body").press(`${mod}+c`);
  await expect(page.locator("#st-hint")).toContainText("copied 2 items");
  const target = await at(page, "sch", [centre(r1)[0], centre(r1)[1] + 25.4]);
  expect(target[1]).toBeLessThan(canvas.y + canvas.height - 10);
  await page.mouse.move(target[0], target[1]);
  await page.locator("body").press(`${mod}+v`);
  const pasted = await until(() => sch(page), (d) => d.symbols.length === doc.symbols.length + 2, "pasted");
  expect(pasted.symbols.map((s: Sym) => s.ref)).toEqual(expect.arrayContaining(["R2", "C2"]));
  expect(symbol(pasted, "R2").at[1]).toBeGreaterThan(r1.at[1] + 20);
  await expect(page.locator('[data-ws="sch"] .inspector h2')).toHaveText("2 items"); // the pasted parts are selected
  // ⌘D duplicates the pasted pair again
  await page.locator("body").press(`${mod}+d`);
  await until(() => sch(page), (d) => d.symbols.length === doc.symbols.length + 4, "duplicated");
  // ⌫ deletes the selection; undo x3 restores the sheet
  await page.locator("body").press("Backspace");
  await until(() => sch(page), (d) => d.symbols.length === doc.symbols.length + 2, "deleted");
  for (let i = 0; i < 3; i++) await page.locator("body").press(`${mod}+z`);
  await until(() => sch(page), (d) => d.symbols.length === doc.symbols.length, "undone");
});

test("schematic: properties panel renames, edits fields and flags", async ({ page }) => {
  await open(page, "sch");
  const panel = page.locator('[data-ws="sch"] .inspector');
  await panel.locator(".link", { hasText: "R1" }).click();
  const ref = panel.locator('[data-edit="reference"]');
  await ref.fill("R10");
  await ref.press("Enter");
  await until(() => sch(page), (d) => !!symbol(d, "R10"), "renamed");
  await expect(panel.locator("h2")).toHaveText("R10");
  // duplicate reference refused
  await panel.locator('[data-edit="reference"]').fill("C1");
  await panel.locator('[data-edit="reference"]').press("Enter");
  await expect(page.locator("#toast")).toContainText("already used");
  // a new field, the value, DNP
  await panel.locator(".new-field-name").fill("MPN");
  await panel.locator(".new-field-value").fill("RC0805FR-071KL");
  await panel.locator("[data-add-field]").click();
  await expect(panel.locator('[data-field="MPN"]')).toHaveValue("RC0805FR-071KL");
  await panel.locator('[data-field="Value"]').fill("1k5");
  await panel.locator('[data-field="Value"]').press("Enter");
  await panel.locator('[data-flag="dnp"]').check();
  const r = await until(() => sch(page).then((d) => symbol(d, "R10")), (s) => s.dnp && s.value === "1k5", "value + DNP");
  expect(r.fields.find((f: { name: string }) => f.name === "MPN").text).toBe("RC0805FR-071KL");
  for (let i = 0; i < 4; i++) await page.locator("body").press(`${mod}+z`);
  await until(() => sch(page), (d) => !!symbol(d, "R1") && !symbol(d, "R1").dnp, "undone");
});

test("board: crossing box, move together, rotate, lock and numeric position", async ({ page }) => {
  await open(page, "pcb");
  const doc = await pcb(page);
  const r1 = footprint(doc, "R1");
  const c1 = footprint(doc, "C1");
  // right-to-left box touching R1 and C1
  await boxSelect(page, "pcb", [c1.bbox[2] + 0.5, c1.bbox[1] - 0.5], [r1.bbox[0] + 0.3, r1.bbox[3] - 0.3]);
  const panel = page.locator('[data-ws="pcb"] .inspector');
  await expect(panel.locator("h2")).toHaveText(/\d+ items/);
  await expect(panel).toContainText("C1");
  await expect(panel).toContainText("R1");
  // drag one: all follow
  const p = await at(page, "pcb", c1.at);
  const q = await at(page, "pcb", [c1.at[0] + 3, c1.at[1] + 1]);
  await page.mouse.move(p[0], p[1]);
  await page.mouse.down();
  await page.mouse.move(q[0], q[1], { steps: 8 });
  await page.mouse.up();
  const moved = await until(() => pcb(page), (d) => footprint(d, "C1").at[0] === c1.at[0] + 3, "moved");
  expect(footprint(moved, "R1").at).toEqual([r1.at[0] + 3, r1.at[1] + 1]);
  // R rotates the selection around its centre
  await page.locator("body").press("r");
  await until(() => pcb(page), (d) => footprint(d, "R1").rot === 90 && footprint(d, "C1").rot === 90, "rotated");
  for (let i = 0; i < 2; i++) await page.locator("body").press(`${mod}+z`);
  await until(() => pcb(page), (d) => footprint(d, "R1").at[0] === r1.at[0] && footprint(d, "R1").rot === r1.rot, "undone");
  // single footprint: lock via L, then a locked drag is refused
  await page.locator("body").press("Escape");
  await panel.locator(".link", { hasText: "R1" }).click();
  await page.locator("body").press("l");
  await until(() => pcb(page), (d) => footprint(d, "R1").locked, "locked");
  await expect(panel.locator('[data-prop="locked"]')).toBeChecked();
  const r = await at(page, "pcb", r1.at);
  const s = await at(page, "pcb", [r1.at[0] + 4, r1.at[1]]);
  await page.mouse.move(r[0], r[1]);
  await page.mouse.down();
  await page.mouse.move(s[0], s[1], { steps: 6 });
  await page.mouse.up();
  await expect(page.locator("#st-hint")).toContainText("locked: R1");
  expect(footprint(await pcb(page), "R1").at).toEqual(r1.at);
  // numeric position + angle in the panel still work on a locked part
  await panel.locator('[data-prop="x"]').fill("120");
  await panel.locator('[data-prop="x"]').press("Enter");
  await until(() => pcb(page), (d) => footprint(d, "R1").at[0] === 120, "x = 120");
  await panel.locator('[data-prop="rot"]').fill("180");
  await panel.locator('[data-prop="rot"]').press("Enter");
  await until(() => pcb(page), (d) => footprint(d, "R1").rot === 180, "180°");
  for (let i = 0; i < 3; i++) await page.locator("body").press(`${mod}+z`);
  await until(() => pcb(page), (d) => !footprint(d, "R1").locked && footprint(d, "R1").at[0] === r1.at[0], "undone");
});

test("board: U selects a net's copper; duplicate and delete footprints", async ({ page }) => {
  await open(page, "pcb");
  const doc = await pcb(page);
  const gnd = doc.tracks.filter((t: { net: string }) => t.net === "GND").length + doc.vias.filter((v: { net: string }) => v.net === "GND").length;
  const t = doc.tracks.find((x: { net: string }) => x.net === "GND");
  const mid = await at(page, "pcb", [(t.a[0] + t.b[0]) / 2, (t.a[1] + t.b[1]) / 2]);
  await page.mouse.click(mid[0], mid[1]);
  await page.locator("body").press("u");
  await expect(page.locator('[data-ws="pcb"] .inspector h2')).toHaveText(gnd > 1 ? `${gnd} items` : "Track");
  await page.locator("body").press("Escape");
  const panel = page.locator('[data-ws="pcb"] .inspector');
  await panel.locator(".link", { hasText: "D1" }).click();
  await page.locator("body").press(`${mod}+d`);
  const dup = await until(() => pcb(page), (d) => d.footprints.length === doc.footprints.length + 1, "duplicated");
  expect(dup.footprints.map((f: { ref: string }) => f.ref)).toContain("D2");
  await expect(panel.locator("h2")).toHaveText("D2");
  await page.locator("body").press("Backspace");
  await until(() => pcb(page), (d) => d.footprints.length === doc.footprints.length, "deleted");
  await page.locator("body").press(`${mod}+z`);
  await page.locator("body").press(`${mod}+z`);
  await until(() => pcb(page), (d) => d.footprints.length === doc.footprints.length, "undone");
});

test("schematic: Alt-drag lasso selects by centre, Shift adds, an empty loop clears", async ({ page }) => {
  await open(page, "sch");
  const xs = [100, 130, 160, 190, 220];
  const refs = ["R2", "R3", "R4", "R5", "R6"];
  const placed = await page.request.post("/api/v1/sch/commands", {
    data: { file: "rc_led.kicad_sch", commands: xs.map((x) => ({ op: "place-symbol", lib_id: "Device:R", at: [x, 170] })) },
  });
  expect(placed.ok()).toBe(true);
  const doc = await until(() => sch(page), (d) => refs.every((r) => symbol(d, r)), "five parts placed");
  // zoom out so the whole row is on screen
  const canvas = (await page.locator('[data-ws="sch"] canvas').boundingBox())!;
  await page.mouse.move(canvas.x + canvas.width / 2, canvas.y + canvas.height / 2);
  await page.mouse.wheel(0, 1500);
  await page.waitForTimeout(300);
  const row: Sym[] = refs.map((r) => symbol(doc, r));
  const centre = (s: Sym) => (s.bbox[0] + s.bbox[2]) / 2;
  const panel = page.locator('[data-ws="sch"] .inspector');
  const selected = async () => (await panel.locator("[data-ref]").allTextContents()).sort();
  // a loop round R2..R4 whose right edge cuts through R5's box but not its centre; R6 is passed by
  const edge = row[3].bbox[0] + 0.5;
  expect(edge).toBeLessThan(centre(row[3]));
  const left = row[0].bbox[0] - 10;
  await lasso(page, "sch", [[left, 150], [edge, 150], [edge, 190], [left, 190]]);
  await expect(panel.locator("h2")).toHaveText("3 items");
  expect(await selected()).toEqual(["R2", "R3", "R4"]);
  // Shift + Alt adds one further part
  const c = centre(row[4]);
  await lasso(page, "sch", [[c - 8, 160], [c + 8, 160], [c + 8, 180], [c - 8, 180]], { shift: true });
  await expect(panel.locator("h2")).toHaveText("4 items");
  expect(await selected()).toEqual(["R2", "R3", "R4", "R6"]);
  // a loop over empty sheet clears the selection
  await lasso(page, "sch", [[100, 120], [200, 120], [200, 140], [100, 140]]);
  await expect(panel).toContainText("Click a part");
  await page.request.post("/api/v1/sch/commands", { data: { file: "rc_led.kicad_sch", commands: xs.map(() => ({ op: "undo" })) } });
});
