// Schematic editor: select, drag (texts follow), rotate, delete, undo/redo,
// wires, labels, re-placing texts, ERC.

import { at, click, drag, expect, mod, open, sch, symbol, test, until } from "./helpers";

type Field = { name: string; at: [number, number] };
type Sym = { uuid: string; at: [number, number]; rot: number; fields: Field[]; pins: { at: [number, number] }[]; bbox: number[]; detached?: boolean };

const offsets = (s: Sym) =>
  Object.fromEntries(s.fields.filter((f) => f.name === "Reference" || f.name === "Value").map((f) => [f.name, [+(f.at[0] - s.at[0]).toFixed(3), +(f.at[1] - s.at[1]).toFixed(3)]]));
const center = (s: Sym): [number, number] => [(s.bbox[0] + s.bbox[2]) / 2, (s.bbox[1] + s.bbox[3]) / 2];

test("dragging a part moves its reference and value with it; undo / redo", async ({ page }) => {
  await open(page, "sch");
  const r1: Sym = symbol(await sch(page), "R1");
  const off = offsets(r1);
  await drag(page, "sch", center(r1), [center(r1)[0] + 12.7, center(r1)[1] + 7.62]);
  const moved: Sym = await until(() => sch(page).then((d) => symbol(d, "R1")), (s) => s.at[0] !== r1.at[0], "R1 moved");
  expect(moved.at).toEqual([r1.at[0] + 12.7, r1.at[1] + 7.62]);
  expect(offsets(moved)).toEqual(off); // the regression: texts used to stay behind
  expect(moved.detached).toBeFalsy();
  // the selection box hugs the part (body + its texts), not the old spot
  expect(moved.bbox[0]).toBeGreaterThan(r1.bbox[2]);
  await page.locator("body").press(`${mod}+z`);
  await until(() => sch(page).then((d) => symbol(d, "R1")), (s) => s.at[0] === r1.at[0], "undo restores R1");
  await page.locator("body").press(`${mod}+Shift+z`);
  await until(() => sch(page).then((d) => symbol(d, "R1")), (s) => s.at[0] === r1.at[0] + 12.7, "redo moves R1 again");
  await page.locator('[data-ws="sch"] [data-act="undo"]').click();
  await until(() => sch(page).then((d) => symbol(d, "R1")), (s) => s.at[0] === r1.at[0], "toolbar undo");
});

test("dragging re-routes attached wires at 90°, and the preview is what the drop writes", async ({ page }) => {
  await open(page, "sch");
  const before = await sch(page);
  const c1: Sym = symbol(before, "C1");
  const [dx, dy] = [-7.62, -10.16]; // up past R1: the wires need an L, a Z and a split at R1's junction
  const a = await at(page, "sch", center(c1));
  const b = await at(page, "sch", [center(c1)[0] + dx, center(c1)[1] + dy]);
  const preview = page.waitForResponse(async (r) => r.url().includes("/preview-move") && (await r.request().postDataJSON()).dy === dy);
  await page.mouse.move(a[0], a[1]);
  await page.mouse.down();
  for (let i = 1; i <= 8; i++) await page.mouse.move(a[0] + ((b[0] - a[0]) * i) / 8, a[1] + ((b[1] - a[1]) * i) / 8);
  const routed: { wires: { pts: [number, number][] }[] } = await (await preview).json();
  await page.mouse.up();
  const moved: Sym = await until(() => sch(page).then((d) => symbol(d, "C1")), (s) => s.at[0] !== c1.at[0], "C1 moved");
  const after = await sch(page);
  const shape = (ws: { pts: [number, number][] }[]) => ws.map((w) => JSON.stringify([...w.pts].sort())).sort();
  expect(shape(after.wires)).toEqual(shape(routed.wires)); // what was shown is what was written
  for (const w of after.wires as { pts: [number, number][] }[]) {
    expect(w.pts).toHaveLength(2);
    expect(w.pts[0][0] === w.pts[1][0] || w.pts[0][1] === w.pts[1][1]).toBe(true); // no diagonals
  }
  for (const pin of moved.pins) {
    expect(after.wires.some((w: { pts: [number, number][] }) => w.pts.some((p) => p[0] === pin.at[0] && p[1] === pin.at[1]))).toBe(true);
  }
  await page.locator("body").press(`${mod}+z`);
  await until(() => sch(page), (d) => d.wires.length === before.wires.length && symbol(d, "C1").at[0] === c1.at[0], "undo restores wires and C1");
});

test("R rotates the selection (texts turn with it), Delete removes it", async ({ page }) => {
  await open(page, "sch");
  const c1: Sym = symbol(await sch(page), "C1");
  const off = offsets(c1);
  await click(page, "sch", center(c1));
  await expect(page.locator('[data-ws="sch"] .inspector h2')).toHaveText("C1");
  await page.locator("body").press("r");
  const turned: Sym = await until(() => sch(page).then((d) => symbol(d, "C1")), (s) => s.rot === 90, "C1 rotated");
  const t = offsets(turned);
  for (const k of Object.keys(off)) {
    expect(t[k][0]).toBeCloseTo(off[k][1], 2); // (x, y) -> (y, -x)
    expect(t[k][1]).toBeCloseTo(-off[k][0], 2);
  }
  await page.locator("body").press("Backspace");
  await until(() => sch(page), (d) => !symbol(d, "C1"), "C1 deleted");
  await page.locator("body").press(`${mod}+z`);
  await page.locator("body").press(`${mod}+z`);
  await until(() => sch(page).then((d) => symbol(d, "C1")), (s) => !!s && s.rot === 0, "C1 back");
});

test("wire tool draws an orthogonal wire, label tool names it", async ({ page }) => {
  await open(page, "sch");
  const before = await sch(page);
  // free space just below the drawing (zoom out a little to have room)
  const canvas = (await page.locator('[data-ws="sch"] canvas').boundingBox())!;
  await page.mouse.move(canvas.x + canvas.width / 2, canvas.y + canvas.height / 2);
  await page.mouse.wheel(0, 500);
  const g = (v: number) => Math.round(v / 1.27) * 1.27;
  const y = g(Math.max(...before.symbols.map((s: Sym) => s.bbox[3])) + 7.62);
  const x = g(Math.min(...before.symbols.map((s: Sym) => s.bbox[0])));
  await page.locator('[data-ws="sch"] [data-tool="wire"]').click();
  await expect(page.locator('[data-ws="sch"] [data-tool="wire"]')).toHaveClass(/sel/);
  await click(page, "sch", [x, y]);
  await click(page, "sch", [x + 10.16, y + 5.08]);
  await page.locator("body").press("Enter");
  const doc = await until(() => sch(page), (d) => d.wires.length >= before.wires.length + 2, "L-shaped wire (2 segments)");
  // label on the new wire
  await page.locator("body").press("l");
  await click(page, "sch", [x + 5.08, y]);
  const ask = page.locator("#ask input");
  await expect(ask).toBeFocused();
  await ask.pressSequentially("E2E_NET");
  await ask.press("Enter");
  const labelled = await until(() => sch(page), (d) => d.labels.some((l: { text: string }) => l.text === "E2E_NET"), "label placed");
  expect(labelled.nets.some((n: { name: string }) => n.name.endsWith("E2E_NET"))).toBe(true);
  await page.locator("body").press("Escape");
  expect(doc.wires.length).toBeGreaterThan(before.wires.length);
});

test("NC, global / hierarchical labels and power quick-place", async ({ page }) => {
  await open(page, "sch");
  const placed = await page.request.post("/api/v1/sch/commands", {
    data: { file: "rc_led.kicad_sch", commands: [{ op: "place-symbol", lib_id: "Device:R", at: [30.48, 80.01] }] },
  });
  expect(placed.ok()).toBe(true);
  await expect(page.locator('[data-ws="sch"] .inspector [data-ref="R2"]')).toBeVisible();
  await page.locator("#fit").click();
  const r2: Sym = symbol(await sch(page), "R2");
  await page.locator('[data-ws="sch"] [data-tool="no-connect"]').click();
  await click(page, "sch", r2.pins[0].at);
  await until(() => sch(page), (d) => d.no_connects.some((n: { at: number[] }) => n.at[0] === r2.pins[0].at[0] && n.at[1] === r2.pins[0].at[1]), "NC placed on R2 pin");

  await page.locator("body").press("g");
  await click(page, "sch", [40.64, 80.01]);
  await expect(page.locator("#ask input")).toBeFocused();
  await page.locator("#ask input").pressSequentially("E2E_GLOBAL");
  await page.locator("#ask input").press("Enter");
  await until(() => sch(page), (d) => d.labels.some((l: { kind: string; text: string }) => l.kind === "global" && l.text === "E2E_GLOBAL"), "global label");

  await page.locator("body").press("h");
  await click(page, "sch", [40.64, 80.01]);
  await expect(page.locator("#ask input")).toBeFocused();
  await page.locator("#ask input").pressSequentially("E2E_HIER");
  await page.locator("#ask input").press("Enter");
  await until(() => sch(page), (d) => d.labels.some((l: { kind: string; text: string }) => l.kind === "hier" && l.text === "E2E_HIER"), "hierarchical label");

  await page.locator("[data-power]").selectOption("GND");
  await expect(page.locator("#st-hint")).toContainText("place power:GND");
  await click(page, "sch", [40.64, 80.01]);
  await until(() => sch(page), (d) => d.symbols.some((s: Sym & { power: boolean; value: string }) => s.power && s.value === "GND" && s.at[0] === 40.64 && s.at[1] === 80.01), "GND power port");
  await page.request.post("/api/v1/sch/commands", { data: { file: "rc_led.kicad_sch", commands: Array.from({ length: 5 }, () => ({ op: "undo" })) } });
});

test("multi-unit parts place remaining units and annotate as one part", async ({ page }) => {
  await open(page, "sch");
  const spot = center(symbol(await sch(page), "R1"));
  await page.locator("#parts-btn").click();
  const drawer = page.locator("#parts");
  await drawer.locator('[data-src="kicad"]').click();
  await drawer.locator(".pd-search input").fill("LM358");
  await drawer.locator(".pd-search button").click();
  await expect(drawer.locator(".pd-preview h3")).toHaveText("LM358");
  await drawer.locator(".pd-preview [data-add]").click();
  await expect(drawer).toBeHidden();
  await expect(page.locator("#st-hint")).toContainText("unit 1/3");

  await click(page, "sch", spot);
  await until(() => sch(page), (d) => d.symbols.filter((s: { lib_id: string }) => s.lib_id === "Amplifier_Operational:LM358").length === 1, "unit 1 placed");
  await expect(page.locator("#st-hint")).toContainText("unit 2/3");
  await page.locator("body").press("u");
  await expect(page.locator("#st-hint")).toContainText("unit 3/3");
  await click(page, "sch", spot);
  await until(() => sch(page), (d) => d.symbols.filter((s: { lib_id: string }) => s.lib_id === "Amplifier_Operational:LM358").length === 2, "unit 3 placed");
  await expect(page.locator("#st-hint")).toContainText("unit 2/3");
  await click(page, "sch", spot);
  const doc = await until(() => sch(page), (d) => d.symbols.filter((s: { lib_id: string }) => s.lib_id === "Amplifier_Operational:LM358").length === 3, "all units placed");
  const units = doc.symbols.filter((s: { lib_id: string }) => s.lib_id === "Amplifier_Operational:LM358");
  expect(units.map((s: { unit: number }) => s.unit).sort()).toEqual([1, 2, 3]);
  expect(new Set(units.map((s: { ref: string }) => s.ref)).size).toBe(1);

  await page.locator('[data-ws="sch"] [data-act="annotate"]').click({ modifiers: ["Shift"] });
  await expect(page.locator("#st-hint")).toHaveText("annotated");
  const annotated = await sch(page);
  const refs = annotated.symbols.filter((s: { power: boolean; unit: number }) => !s.power && s.unit === 1).map((s: { ref: string }) => s.ref);
  expect(new Set(refs).size).toBe(refs.length);
  expect(refs.every((r: string) => !r.includes("?"))).toBe(true);
  const grouped = annotated.symbols.filter((s: { lib_id: string }) => s.lib_id === "Amplifier_Operational:LM358");
  expect(new Set(grouped.map((s: { ref: string }) => s.ref)).size).toBe(1);
  await page.request.post("/api/v1/sch/commands", { data: { file: "rc_led.kicad_sch", commands: Array.from({ length: 4 }, () => ({ op: "undo" })) } });
});

test("drawing tools create editable text, shapes, buses and images", async ({ page }) => {
  await open(page, "sch");
  const before = await sch(page);
  const canvas = (await page.locator('[data-ws="sch"] canvas').boundingBox())!;
  await page.mouse.move(canvas.x + canvas.width / 2, canvas.y + canvas.height / 2);
  await page.mouse.wheel(0, 500);
  const g = (v: number) => Math.round(v / 1.27) * 1.27;
  const y = g(Math.max(...before.symbols.map((s: Sym) => s.bbox[3])) + 20.32);
  const x = g(Math.min(...before.symbols.map((s: Sym) => s.bbox[0])));
  const draw = page.locator("[data-draw]");

  await page.locator("body").press("t");
  await click(page, "sch", [x, y]);
  await expect(page.locator("#ask input")).toBeFocused();
  await page.locator("#ask input").pressSequentially("E2E_NOTE");
  await page.locator("#ask input").press("Enter");
  await until(() => sch(page), (d) => d.texts.some((t: { text: string }) => t.text === "E2E_NOTE"), "text added");
  await page.locator("body").press("Escape");
  await click(page, "sch", [x, y]);
  await expect(page.locator('[data-ws="sch"] .inspector [data-note-text]')).toBeVisible();
  await page.locator('[data-ws="sch"] .inspector [data-note-text]').fill("E2E_EDITED");
  await page.locator('[data-ws="sch"] .inspector [data-note-text]').press("Tab");
  await until(() => sch(page), (d) => d.texts.some((t: { text: string }) => t.text === "E2E_EDITED"), "text edited");

  await draw.selectOption("text_box");
  await click(page, "sch", [x, y]);
  await click(page, "sch", [x + 5.08, y - 5.08]);
  await expect(page.locator("#ask input")).toBeFocused();
  await page.locator("#ask input").pressSequentially("E2E_BOX");
  await page.locator("#ask input").press("Enter");
  await draw.selectOption("polyline");
  await click(page, "sch", [x, y]);
  await click(page, "sch", [x + 5.08, y - 5.08]);
  await click(page, "sch", [x + 10.16, y]);
  await page.locator("body").press("Enter");
  await draw.selectOption("rectangle");
  await click(page, "sch", [x, y]);
  await click(page, "sch", [x + 5.08, y - 5.08]);
  await draw.selectOption("circle");
  await click(page, "sch", [x, y]);
  await click(page, "sch", [x + 5.08, y]);
  await draw.selectOption("arc");
  await click(page, "sch", [x, y]);
  await click(page, "sch", [x + 2.54, y - 5.08]);
  await click(page, "sch", [x + 5.08, y]);
  await page.locator('[data-ws="sch"] [data-tool="bus"]').click();
  await click(page, "sch", [x, y]);
  await click(page, "sch", [x + 5.08, y]);
  await page.locator("body").press("Enter");
  await page.locator('[data-ws="sch"] [data-tool="bus_entry"]').click();
  await click(page, "sch", [x + 5.08, y]);
  await expect(page.locator("#st-hint")).toHaveText("bus entry placed");
  const png = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==", "base64");
  await page.locator("[data-image-file]").setInputFiles({ name: "dot.png", mimeType: "image/png", buffer: png });
  await expect(page.locator("#st-hint")).toContainText("place image");
  await click(page, "sch", [x, y]);

  const doc = await until(() => sch(page), (d) => d.images.length === 1 && d.texts.some((t: { text: string }) => t.text === "E2E_BOX"), "all drawings added");
  expect(doc.texts.some((t: { text: string }) => t.text === "E2E_EDITED")).toBe(true);
  expect(new Set(doc.graphics.map((g: { t: string }) => g.t))).toEqual(new Set(["poly", "rect", "circle", "arc"]));
  expect(doc.wires.some((w: { kind: string }) => w.kind === "bus")).toBe(true);
  expect(doc.wires.some((w: { kind: string }) => w.kind === "bus_entry")).toBe(true);
  expect(doc.images[0].px).toEqual([1, 1]);
  await page.request.post("/api/v1/sch/commands", { data: { file: "rc_led.kicad_sch", commands: Array.from({ length: 10 }, () => ({ op: "undo" })) } });
});

test("page and title-block settings edit through the inspector", async ({ page }) => {
  await open(page, "sch");
  const insp = page.locator('[data-ws="sch"] .inspector');
  await insp.locator("[data-page-size]").selectOption("A3");
  await insp.locator("[data-page-portrait]").check();
  await insp.locator('[data-title-field="title"]').fill("E2E Phase 2");
  await insp.locator('[data-title-field="title"]').press("Tab");
  const doc = await until(() => sch(page), (d) => d.title_block.title === "E2E Phase 2" && d.paper.portrait, "page settings applied");
  expect(doc.paper).toEqual({ size: "A3", w: 297, h: 420, portrait: true });
  expect(doc.title_block.title).toBe("E2E Phase 2");
  await page.request.post("/api/v1/sch/commands", { data: { file: "rc_led.kicad_sch", commands: [{ op: "undo" }, { op: "undo" }, { op: "undo" }] } });
});

test("a moved part is not flagged, and Re-place texts puts them at the library spot", async ({ page }) => {
  await open(page, "sch");
  // (the detection of texts left behind by older moves is unit-tested in
  // tests/test_editor_fixes.py: moves through the API can no longer do it)
  const r1: Sym = symbol(await sch(page), "R1");
  const res = await page.request.post("/api/v1/sch/commands", {
    data: { file: "rc_led.kicad_sch", commands: [{ op: "move-symbol", uuid: r1.uuid, at: [r1.at[0] + 50.8, r1.at[1] + 25.4] }] },
  });
  expect(res.ok()).toBe(true);
  await expect(page.locator('[data-ws="sch"] .inspector .warn')).toHaveCount(0);
  await page.locator('[data-ws="sch"] .inspector [data-ref="R1"]').click();
  await page.locator('[data-ws="sch"] .inspector [data-reset]').click();
  await expect(page.locator("#st-hint")).toContainText("texts re-placed");
  const fixed: Sym = symbol(await sch(page), "R1");
  for (const f of fixed.fields.filter((x) => x.name === "Reference")) {
    expect(f.at[0]).toBeGreaterThan(fixed.bbox[0] - 3);
    expect(f.at[0]).toBeLessThan(fixed.bbox[2] + 3);
  }
  await page.request.post("/api/v1/sch/commands", { data: { file: "rc_led.kicad_sch", commands: [{ op: "undo" }, { op: "undo" }] } });
});

test("ERC runs through kicad-cli and lists violations with markers", async ({ page }) => {
  await open(page, "sch");
  await page.locator('[data-ws="sch"] [data-act="erc"]').click();
  const panel = page.locator('#bottom .checks[data-for="sch"]');
  await expect(panel).toContainText("ERC", { timeout: 60_000 });
  await expect(panel).toContainText(/errors, \d+ warnings/, { timeout: 60_000 });
  // the count of the findings is on the tab and on the status bar button
  const found = await panel.locator(".ck-row").count();
  await expect(page.locator("#checks-btn")).toHaveText(found ? `Checks ${found}` : "Checks");
  await panel.locator("[data-close]").click(); // Clear: the result goes, and with nothing left the panel closes
  await expect(panel).toBeHidden();
  await expect(page.locator("#bottom")).toBeHidden();
  await expect(page.locator("#checks-btn")).toHaveText("Checks");
});

test("panning and zooming the canvas keep the editor responsive", async ({ page }) => {
  await open(page, "sch");
  const canvas = page.locator('[data-ws="sch"] canvas');
  const box = (await canvas.boundingBox())!;
  const zoom = page.locator("#st-zoom");
  const z0 = await zoom.textContent();
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.wheel(0, -400);
  await expect(zoom).not.toHaveText(z0!);
  await page.locator("#fit").click();
  await page.locator("body").press("f");
  await expect(zoom).toHaveText(z0!); // fit returns to the same view
  await page.mouse.move(box.x + box.width / 3, box.y + box.height / 2);
  await expect(page.locator("#st-cursor")).toContainText("mm");
  // right-drag pans (left-drag on empty canvas draws a selection box, as in KiCad)
  const parts = (await sch(page)).symbols.map((s: Sym) => s.at.join());
  const before = await page.evaluate(() => (window as unknown as { __netloom: { client(w: string, p: number[]): number[] } }).__netloom.client("sch", [0, 0]));
  await page.mouse.move(box.x + 30, box.y + box.height - 30);
  await page.mouse.down({ button: "right" });
  await page.mouse.move(box.x + 110, box.y + box.height - 70, { steps: 5 });
  await page.mouse.up({ button: "right" });
  expect((await sch(page)).symbols.map((s: Sym) => s.at.join())).toEqual(parts); // nothing moved
  const after = await page.evaluate(() => (window as unknown as { __netloom: { client(w: string, p: number[]): number[] } }).__netloom.client("sch", [0, 0]));
  expect(after[0] - before[0]).toBeCloseTo(80, -1);
});

test("the inspector's Datasheet entry opens an in-app datasheet tab, no popup", async ({ page }) => {
  await open(page, "sch");
  const r1: Sym = symbol(await sch(page), "R1");
  await click(page, "sch", center(r1));
  const inspector = page.locator('[data-ws="sch"] .inspector');
  await inspector.locator('input[data-field="Datasheet"]').fill("https://example.com/r1.pdf");
  await inspector.locator('input[data-field="Datasheet"]').press("Enter");
  const entry = inspector.locator("[data-datasheet]");
  await expect(entry).toHaveCount(1);
  expect(await inspector.locator('a[href="https://example.com/r1.pdf"]').count()).toBe(0);
  const popups: unknown[] = [];
  page.on("popup", (p) => popups.push(p));
  await entry.click();
  await expect(page.locator("#datasheet .ds-tab")).toHaveCount(1);
  expect(popups).toHaveLength(0);
  expect(await page.evaluate(() => (window as unknown as { __netloom: { current(): string } }).__netloom.current())).toBe("sch");
});
