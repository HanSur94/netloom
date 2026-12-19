// Board tools of the PCB workspace: outline dialog (presets, DXF), autoplace
// options, board setup, and the autorouter panel (with the stand-in router of
// e2e/serve.py). They work on the copper-less copies bare / unrouted, so the
// sample board the other suites use stays as it is.

import { click, expect, open, pcb, test, until } from "./helpers";

const DXF = (() => {
  const line = (a: number[], b: number[]) => ["0", "LINE", "8", "OUTLINE", "10", a[0], "20", a[1], "11", b[0], "21", b[1]];
  const circle = (c: number[], r: number) => ["0", "CIRCLE", "8", "OUTLINE", "10", c[0], "20", c[1], "40", r];
  return ["0", "SECTION", "2", "HEADER", "9", "$INSUNITS", "70", "4", "0", "ENDSEC",
    "0", "SECTION", "2", "TABLES", "0", "TABLE", "2", "LAYER", "0", "LAYER", "2", "0", "70", "0", "0", "LAYER", "2", "OUTLINE", "70", "0", "0", "ENDTAB", "0", "ENDSEC",
    "0", "SECTION", "2", "ENTITIES", ...line([0, 0], [60, 0]), ...line([60, 0], [60, 40]), ...line([60, 40], [0, 40]), ...line([0, 40], [0, 0]),
    ...circle([4, 4], 1.6), ...circle([56, 4], 1.6), "0", "ENDSEC", "0", "EOF"].join("\n") + "\n";
})();

const edge = async (page: import("@playwright/test").Page, file: string) =>
  (await pcb(page, file)).graphics.filter((g: { layer: string }) => g.layer === "Edge.Cuts");

test("outline dialog: a DXF is previewed before anything is written, cancel writes nothing, a preset draws once", async ({ page }) => {
  await open(page, "pcb", "bare.kicad_pcb");
  const writes: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST" && /outline\/(preset|dxf-import)/.test(r.url())) writes.push(r.url());
  });
  await page.locator('[data-ws="pcb"] [data-act="outline"]').click();
  const dlg = page.locator("#outline");
  await expect(dlg).toBeVisible();
  await expect(dlg.locator("[data-shape-pick] option")).toHaveText(["Rectangle", "Rounded rectangle", "Circle", "Polygon"]);
  // DXF: layers first, then the preview of the chosen layer; no confirm before that
  await dlg.locator('[data-tab="dxf"]').click();
  await expect(dlg.locator("[data-apply]")).toBeDisabled();
  await dlg.locator("[data-dxf-file]").setInputFiles({ name: "board.dxf", mimeType: "application/dxf", buffer: Buffer.from(DXF) });
  await expect(dlg.locator("[data-dxf-layer] option")).toHaveText(["choose a layer…", "0", "OUTLINE"]);
  await expect(dlg.locator("[data-apply]")).toBeDisabled();
  await dlg.locator("[data-dxf-layer]").selectOption("0"); // nothing on that layer: the server's message, no confirm
  await expect(dlg.locator(".ol-msg")).toContainText("no supported entity");
  await expect(dlg.locator("[data-apply]")).toBeDisabled();
  await dlg.locator("[data-dxf-layer]").selectOption("OUTLINE");
  await expect(dlg.locator(".ol-svg")).toBeVisible();
  await expect(dlg.locator(".ol-sum")).toContainText("60 × 40 mm, 3 loops, 2 mounting-hole candidates");
  await expect(dlg.locator("[data-dxf-holes]")).not.toBeChecked();
  await expect(dlg.locator("[data-apply]")).toBeEnabled();
  await dlg.locator("[data-close]").last().click(); // Cancel
  await expect(dlg).toBeHidden();
  expect(writes).toEqual([]);
  expect(await edge(page, "bare.kicad_pcb")).toHaveLength(0);
  // a preset: invalid values stay in the dialog, a good one is drawn and shown
  await page.locator('[data-ws="pcb"] [data-act="outline"]').click();
  await dlg.locator("[data-shape-pick]").selectOption("rounded");
  await dlg.locator('[data-field="corner_radius"]').fill("99");
  await dlg.locator("[data-apply]").click();
  await expect(dlg.locator(".ol-msg")).toContainText("corner_radius must be");
  await expect(dlg).toBeVisible();
  await dlg.locator('[data-field="corner_radius"]').fill("3");
  await dlg.locator("[data-apply]").click();
  await expect(dlg).toBeHidden();
  await expect(page.locator("#st-hint")).toContainText("rounded outline drawn");
  expect((await edge(page, "bare.kicad_pcb")).length).toBe(8); // 4 lines + 4 arcs
  // drawn once: a second outline is refused, in the dialog
  await page.locator('[data-ws="pcb"] [data-act="outline"]').click();
  await dlg.locator("[data-apply]").click();
  await expect(dlg.locator(".ol-msg")).toContainText("already has an outline");
  expect((await edge(page, "bare.kicad_pcb")).length).toBe(8);
  await dlg.locator("[data-close]").first().click();
  // one undo takes the whole outline away
  await page.locator('[data-ws="pcb"] [data-act="undo"]').click();
  await expect.poll(async () => (await edge(page, "bare.kicad_pcb")).length).toBe(0);
});

test("outline dialog: a board size fills width and height, notes JLCPCB, and is drawn as a 100 x 100 rectangle", async ({ page }) => {
  await open(page, "pcb", "bare.kicad_pcb");
  await page.locator('[data-ws="pcb"] [data-act="outline"]').click();
  const dlg = page.locator("#outline");
  const size = dlg.locator("[data-size-pick]");
  const note = dlg.locator(".ol-size-note");
  await expect(size.locator("option")).toHaveText(["50 × 50 mm", "80 × 80 mm", "100 × 100 mm · JLCPCB low price", "100 × 160 mm (Eurocard)", "Custom"]);
  await expect(size).toHaveValue("custom");
  await expect(dlg.locator('[data-field="width"]')).toHaveValue("50");
  await expect(dlg.locator('[data-field="height"]')).toHaveValue("30");
  await expect(note).toBeHidden();
  await size.selectOption({ label: "100 × 100 mm · JLCPCB low price" });
  await expect(dlg.locator('[data-field="width"]')).toHaveValue("100");
  await expect(dlg.locator('[data-field="height"]')).toHaveValue("100");
  await expect(note).toBeVisible();
  await expect(note).toContainText("up to 102 × 102 mm");
  await expect(note).toContainText("2026-12-11");
  await expect(note.locator("a")).toHaveAttribute("href", "https://jlcpcb.com/help/article/in-what-cases-will-there-be-charged-extra");
  const post = page.waitForRequest((r) => r.method() === "POST" && /outline\/preset/.test(r.url()));
  await dlg.locator("[data-apply]").click();
  expect((await post).postDataJSON()).toEqual({ shape: "rect", width: 100, height: 100 });
  await expect(dlg).toBeHidden();
  await expect.poll(async () => {
    const pts: number[][] = (await edge(page, "bare.kicad_pcb")).flatMap((g: { points: number[][] }) => g.points);
    const span = (i: number) => Math.round((Math.max(...pts.map((p) => p[i])) - Math.min(...pts.map((p) => p[i]))) * 1000) / 1000;
    return pts.length ? [span(0), span(1)] : [];
  }).toEqual([100, 100]);
  await page.locator('[data-ws="pcb"] [data-act="undo"]').click();
  await expect.poll(async () => (await edge(page, "bare.kicad_pcb")).length).toBe(0);
});

test("outline dialog: a size switches circle/polygon to rectangle, keeps a rounded radius, typing resets it to Custom", async ({ page }) => {
  await open(page, "pcb", "bare.kicad_pcb");
  await page.locator('[data-ws="pcb"] [data-act="outline"]').click();
  const dlg = page.locator("#outline");
  const shape = dlg.locator("[data-shape-pick]");
  const size = dlg.locator("[data-size-pick]");
  await shape.selectOption("circle");
  await size.selectOption({ label: "80 × 80 mm" });
  await expect(shape).toHaveValue("rect");
  await expect(dlg.locator('[data-field="width"]')).toHaveValue("80");
  await expect(dlg.locator('[data-field="height"]')).toHaveValue("80");
  await shape.selectOption("rounded");
  await dlg.locator('[data-field="corner_radius"]').fill("5");
  await size.selectOption({ label: "100 × 160 mm (Eurocard)" });
  await expect(shape).toHaveValue("rounded");
  await expect(dlg.locator('[data-field="corner_radius"]')).toHaveValue("5");
  await expect(dlg.locator('[data-field="height"]')).toHaveValue("160");
  await expect(dlg.locator(".ol-size-note")).toBeHidden();
  await size.selectOption({ label: "100 × 100 mm · JLCPCB low price" });
  await dlg.locator('[data-field="width"]').fill("120");
  await expect(size).toHaveValue("custom");
  await expect(dlg.locator(".ol-size-note")).toBeHidden();
  await size.selectOption("custom");
  await expect(dlg.locator('[data-field="width"]')).toHaveValue("120");
});

test("a DXF outline is imported with its holes and undone in one step", async ({ page }) => {
  await open(page, "pcb", "bare.kicad_pcb");
  await page.locator('[data-ws="pcb"] [data-act="outline"]').click();
  const dlg = page.locator("#outline");
  await dlg.locator('[data-tab="dxf"]').click();
  await dlg.locator("[data-dxf-file]").setInputFiles({ name: "board.dxf", mimeType: "application/dxf", buffer: Buffer.from(DXF) });
  await dlg.locator("[data-dxf-layer]").selectOption("OUTLINE");
  await dlg.locator("[data-dxf-holes]").check();
  await dlg.locator("[data-apply]").click();
  await expect(dlg).toBeHidden();
  const doc = await pcb(page, "bare.kicad_pcb");
  expect(doc.graphics.filter((g: { layer: string }) => g.layer === "Edge.Cuts")).toHaveLength(4);
  expect(doc.footprints).toHaveLength(6); // the two circles became NPTH holes
  await page.locator('[data-ws="pcb"] [data-act="undo"]').click();
  await expect.poll(async () => (await pcb(page, "bare.kicad_pcb")).footprints.length).toBe(4);
  expect(await edge(page, "bare.kicad_pcb")).toHaveLength(0);
});

test("autoplace: the command reports what it did; the options popover sends only what was changed", async ({ page }) => {
  await open(page, "pcb", "unrouted.kicad_pcb");
  const bodies: Record<string, unknown>[] = [];
  page.on("request", (r) => {
    if (r.url().endsWith("/api/v1/pcb/autoplace")) bodies.push(r.postDataJSON());
  });
  await page.locator('[data-ws="pcb"] [data-act="autoplace"]').click();
  await expect(page.locator("#st-hint")).toContainText("every part is already inside the outline");
  await page.locator('[data-ws="pcb"] [data-act="autoplace-opts"]').click();
  const pop = page.locator('[data-ws="pcb"] .autoplace-pop');
  await expect(pop).toBeVisible();
  await expect(pop.locator('[data-opt="onlySelected"]')).toBeDisabled(); // nothing is selected
  await pop.locator('[data-opt="effort"]').fill("99");
  await pop.locator("[data-run]").click();
  await expect(pop.locator(".ap-out")).toHaveText("effort must be 1 to 12");
  await pop.locator('[data-opt="effort"]').fill("3");
  await pop.locator('[data-opt="side"]').selectOption("front");
  await pop.locator('[data-opt="connectors"]').uncheck();
  await pop.locator("[data-run]").click();
  await expect(pop.locator(".ap-out")).toContainText("every part is already inside the outline");
  expect(bodies).toHaveLength(2);
  expect(bodies[0]).toMatchObject({ file: "unrouted.kicad_pcb" });
  expect(Object.keys(bodies[0]).sort()).toEqual(["client", "file"]);
  expect(bodies[1]).toMatchObject({ side: "front", effort: 3, connectors: false });
  expect(bodies[1]).not.toHaveProperty("decoupling");
  // only the selected part is placed again
  await page.locator('[data-ws="pcb"] .inspector .link', { hasText: "R1" }).click();
  await pop.locator("[data-close]").click();
  await page.locator('[data-ws="pcb"] [data-act="autoplace-opts"]').click();
  await expect(pop).toContainText("(1 selected)");
  await pop.locator('[data-opt="onlySelected"]').check();
  await pop.locator("[data-run]").click();
  await expect(pop.locator(".ap-out")).toContainText("1 part placed");
  expect(bodies[2]).toMatchObject({ only: ["R1"] });
  await page.locator('[data-ws="pcb"] [data-act="undo"]').click();
});

test("board setup: presets fill the minimums, a net class and the layer count are saved and read back", async ({ page }) => {
  await open(page, "pcb", "unrouted.kicad_pcb");
  await page.locator('[data-ws="pcb"] [data-act="board-setup"]').click();
  const dlg = page.locator("#board-setup");
  await expect(dlg.locator('[data-rule="min_track_width"]')).toHaveValue("0.2");
  await dlg.locator("[data-preset]").selectOption("jlcpcb-2l");
  await dlg.locator("[data-fill]").click();
  await expect(dlg.locator('[data-rule="min_track_width"]')).toHaveValue("0.127");
  await expect(dlg.locator(".bsu-msg")).toContainText("not saved yet");
  await dlg.locator('[data-rule="min_via_drill"]').fill("abc");
  await dlg.locator("[data-save]").click();
  await expect(dlg.locator(".bsu-msg")).toHaveText("Minimum via drill must be a number");
  await dlg.locator('[data-rule="min_via_drill"]').fill("0.3");
  await dlg.locator('[data-tab="classes"]').click();
  await dlg.locator("[data-add-class]").click();
  const row = dlg.locator("[data-class-row]").last();
  await row.locator("[data-class-name]").fill("E2E");
  await row.locator('[data-col="track_width"]').fill("0.5");
  await row.locator("[data-class-nets]").fill("ZZ_NOPE*");
  await dlg.locator('[data-tab="rules"]').click(); // the tabs keep what was typed
  await expect(dlg.locator('[data-rule="min_track_width"]')).toHaveValue("0.127");
  await dlg.locator('[data-tab="stackup"]').click();
  await dlg.locator("[data-layers]").selectOption("4");
  await dlg.locator("[data-save]").click();
  await expect(dlg).toBeHidden();
  const setup = (await (await page.request.get("/api/v1/pcb/setup?file=unrouted.kicad_pcb")).json()).setup;
  expect(setup.rules.min_track_width).toBe(0.127);
  expect(setup.classes.find((c: { name: string }) => c.name === "E2E")).toMatchObject({ track_width: 0.5, nets: ["ZZ_NOPE*"] });
  expect(setup.layers.copper).toEqual(["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]);
  await expect(page.locator('[data-ws="pcb"] .layers [data-layer="In1.Cu"]')).toBeVisible();
  await expect(page.locator('[data-ws="pcb"] .layers [data-layer="In1.Cu"] .ly-name')).toHaveText("Inner copper 1");
  await expect(page.locator('[data-ws="pcb"] .layers [data-layer="In2.Cu"] .ly-name')).toHaveText("Inner copper 2");
  // back to what the other suites expect of the project
  const back = await page.request.post("/api/v1/pcb/setup", {
    data: { file: "unrouted.kicad_pcb", patch: { layers: 2, rules: { min_track_width: 0.2, min_clearance: 0, min_via_diameter: 0.5, min_annular_width: 0.1, min_hole_to_hole: 0.25, min_copper_edge_clearance: 0.5 }, classes: [setup.classes[0]] } },
  });
  expect(back.ok()).toBeTruthy();
});

test("board setup: 'From current…' sizes a class's track width into the form, only Save writes it", async ({ page }) => {
  await open(page, "pcb", "unrouted.kicad_pcb");
  const saves: string[] = [];
  const calcs: unknown[] = [];
  page.on("request", (r) => {
    if (r.method() !== "POST") return;
    if (/pcb\/setup/.test(r.url())) saves.push(r.url());
    if (/api\/v1\/calc/.test(r.url())) calcs.push(r.postDataJSON());
  });
  await page.locator('[data-ws="pcb"] [data-act="board-setup"]').click();
  const dlg = page.locator("#board-setup");
  await dlg.locator('[data-tab="classes"]').click();
  const row = dlg.locator("[data-class-row]").first();
  const track = row.locator('[data-col="track_width"]');
  const was = await track.inputValue();
  const wasClearance = await row.locator('[data-col="clearance"]').inputValue();
  await row.locator('[data-col="clearance"]').fill("0.31"); // typed, not saved: must survive
  // an error leaves the track width alone and the prompt open
  await dlg.getByRole("button", { name: "From current… (Default)" }).click();
  const prompt = dlg.locator(".bsu-calc-row");
  await expect(prompt.locator('[data-calc="copper_um"]')).toHaveValue("35");
  await prompt.locator('[data-calc="current_a"]').fill("0");
  await prompt.locator("[data-calc-run]").click();
  await expect(prompt.locator(".bsu-calc-err")).toContainText("current_a must be > 0");
  await expect(track).toHaveValue(was);
  // cancel changes nothing
  await prompt.locator("[data-calc-cancel]").click();
  await expect(prompt).toHaveCount(0);
  await expect(track).toHaveValue(was);
  // 2 A / 10 K / 35 µm gives 0.93
  await dlg.getByRole("button", { name: "From current… (Default)" }).click();
  await prompt.locator('[data-calc="current_a"]').fill("2");
  await prompt.locator('[data-calc="rise_k"]').fill("10");
  await prompt.locator("[data-calc-run]").click();
  await expect(track).toHaveValue("0.93");
  await expect(prompt).toHaveCount(0);
  await expect(row.locator('[data-col="clearance"]')).toHaveValue("0.31");
  await expect(dlg.locator(".bsu-msg")).toContainText("Not saved yet");
  expect(calcs.at(-1)).toMatchObject({ kind: "trace-width", current_a: 2, rise_k: 10, copper_um: 35, internal: false });
  expect(saves).toEqual([]);
  await dlg.locator("[data-save]").click();
  await expect(dlg).toBeHidden();
  expect(saves).toHaveLength(1);
  const setup = (await (await page.request.get("/api/v1/pcb/setup?file=unrouted.kicad_pcb")).json()).setup;
  expect(setup.classes[0]).toMatchObject({ name: "Default", track_width: 0.93, clearance: 0.31 });
  const back = await page.request.post("/api/v1/pcb/setup", {
    data: { file: "unrouted.kicad_pcb", patch: { classes: [{ ...setup.classes[0], track_width: Number(was), clearance: Number(wasClearance) }] } },
  });
  expect(back.ok()).toBeTruthy();
});

test("board setup: six copper layers, stepped through with + and -, autorouted on all of them", async ({ page }) => {
  await open(page, "pcb", "unrouted.kicad_pcb");
  await page.locator('[data-ws="pcb"] [data-act="board-setup"]').click();
  const dlg = page.locator("#board-setup");
  await dlg.locator('[data-tab="stackup"]').click();
  await expect(dlg.locator("[data-layers] option")).toHaveText(["2", "4", "6", "8"]);
  await dlg.locator("[data-layers]").selectOption("6");
  await dlg.locator("[data-save]").click();
  await expect(dlg).toBeHidden();
  const six = ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"];
  const setup = (await (await page.request.get("/api/v1/pcb/setup?file=unrouted.kicad_pcb")).json()).setup;
  expect(setup.layers.copper).toEqual(six);
  expect(setup.stackup.filter((r: { type: string }) => r.type === "copper").map((r: { name: string }) => r.name)).toEqual(six);
  const layers = page.locator('[data-ws="pcb"] .layers');
  await expect(layers.locator('[data-layer="In3.Cu"] .ly-name')).toHaveText("Inner copper 3");
  await expect(layers.locator('[data-layer="In4.Cu"] .ly-name')).toHaveText("Inner copper 4");
  await page.locator("body").press("PageUp");
  for (const name of six.slice(1)) {
    await page.locator("body").press("+");
    await expect(layers.locator(`[data-layer="${name}"]`)).toHaveClass(/active/);
  }
  await page.locator("body").press("-");
  await expect(layers.locator('[data-layer="In4.Cu"]')).toHaveClass(/active/);
  // the stackup tab shows the six-layer stackup with its five dielectrics
  await page.locator('[data-ws="pcb"] [data-act="board-setup"]').click();
  await dlg.locator('[data-tab="stackup"]').click();
  await expect(dlg.locator("[data-layers]")).toHaveValue("6");
  await expect(dlg.locator("[data-stack-row]").filter({ hasText: "dielectric 5" })).toHaveCount(1);
  await dlg.locator(".dlg-foot [data-close]").click();
  // a multilayer board routes on every layer unless told otherwise
  await page.locator('[data-ws="pcb"] [data-act="autoroute"]').click();
  const panel = page.locator('[data-ws="pcb"] .route-panel');
  await expect(panel.locator("[data-route-preset]")).toHaveValue("multilayer-planes");
  for (const name of six) await expect(panel.locator(`[data-route-layer][value="${name}"]`)).toBeChecked();
  await panel.locator('[data-route="close"]').click();
  const back = await page.request.post("/api/v1/pcb/setup", { data: { file: "unrouted.kicad_pcb", patch: { layers: 2 } } });
  expect(back.ok()).toBeTruthy();
});

test("board setup: eight copper layers, a track on In6.Cu, autorouted on all of them", async ({ page }) => {
  await open(page, "pcb", "unrouted.kicad_pcb");
  await page.locator('[data-ws="pcb"] [data-act="board-setup"]').click();
  const dlg = page.locator("#board-setup");
  await dlg.locator('[data-tab="stackup"]').click();
  await dlg.locator("[data-layers]").selectOption("8");
  await dlg.locator("[data-save]").click();
  await expect(dlg).toBeHidden();
  const eight = ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "In5.Cu", "In6.Cu", "B.Cu"];
  const setup = (await (await page.request.get("/api/v1/pcb/setup?file=unrouted.kicad_pcb")).json()).setup;
  expect(setup.layers.copper).toEqual(eight);
  expect(setup.stackup.filter((r: { type: string }) => r.type === "copper").map((r: { name: string }) => r.name)).toEqual(eight);
  const layers = page.locator('[data-ws="pcb"] .layers');
  await expect(layers.locator('[data-layer="In5.Cu"] .ly-name')).toHaveText("Inner copper 5");
  await expect(layers.locator('[data-layer="In6.Cu"] .ly-name')).toHaveText("Inner copper 6");
  await page.locator("body").press("PageUp");
  for (const name of eight.slice(1)) {
    await page.locator("body").press("+");
    await expect(layers.locator(`[data-layer="${name}"]`)).toHaveClass(/active/);
  }
  await expect(layers.locator('[data-layer="In6.Cu"] .sw')).toBeVisible();
  await page.locator("body").press("-");
  await expect(layers.locator('[data-layer="In6.Cu"]')).toHaveClass(/active/);
  // a track drawn while In6.Cu is active lands on In6.Cu
  await page.locator("body").press("x");
  await click(page, "pcb", [111.9375, 115]);
  await click(page, "pcb", [112.5, 115]);
  await click(page, "pcb", [113, 115.5]);
  await page.locator("body").press("Enter");
  const doc = await until(() => pcb(page, "unrouted.kicad_pcb"), (d) => d.tracks.length > 0, "track added");
  expect(doc.tracks.every((t: { layer: string }) => t.layer === "In6.Cu")).toBe(true);
  await page.locator("body").press("Escape");
  // the autorouter starts on the multilayer preset with all eight layers
  await page.locator('[data-ws="pcb"] [data-act="autoroute"]').click();
  const panel = page.locator('[data-ws="pcb"] .route-panel');
  await expect(panel.locator("[data-route-preset]")).toHaveValue("multilayer-planes");
  for (const name of eight) await expect(panel.locator(`[data-route-layer][value="${name}"]`)).toBeChecked();
  await panel.locator('[data-route="close"]').click();
  // back to two layers: refused while a track sits on In6.Cu, so take it away first
  await page.locator('[data-ws="pcb"] [data-act="undo"]').click();
  await until(() => pcb(page, "unrouted.kicad_pcb"), (d) => d.tracks.length === 0, "track undone");
  const back = await page.request.post("/api/v1/pcb/setup", { data: { file: "unrouted.kicad_pcb", patch: { layers: 2 } } });
  expect(back.ok()).toBeTruthy();
});

test("autorouter panel: start, live progress, finish, apply; then stop with keep", async ({ page }) => {
  await open(page, "pcb", "unrouted.kicad_pcb");
  await page.locator('[data-ws="pcb"] [data-act="autoroute"]').click();
  const panel = page.locator('[data-ws="pcb"] .route-panel');
  await expect(panel.locator("[data-route-preset] option")).toHaveText(["1-layer", "Fast 2-layer", "Balanced 2-layer", "Multilayer with planes", "Aggressive reroute"]);
  await panel.locator("[data-route-preset]").selectOption("1-layer"); // a preset pre-selects its layers
  await expect(panel.locator('[data-route-layer][value="F.Cu"]')).toBeChecked();
  await expect(panel.locator('[data-route-layer][value="B.Cu"]')).not.toBeChecked();
  await panel.locator("[data-route-preset]").selectOption("fast-2-layer");
  await expect(panel.locator('[data-route-layer][value="B.Cu"]')).toBeChecked();
  // a run: start is off while it goes, the router's lines arrive without a reload
  await panel.locator('[data-route="start"]').click();
  await expect(panel.locator(".rt-state")).toHaveText("routing…");
  await expect(panel.locator('[data-route="start"]')).toBeDisabled();
  await expect(panel.locator('[data-route="stop"]')).toBeVisible();
  await expect(panel.locator(".rt-log")).toContainText("standin: pass 1 of 4");
  await expect(panel.locator(".rt-state")).toHaveText("finished", { timeout: 30_000 });
  await expect(panel.locator(".rt-log")).toContainText("standin: pass 4 of 4");
  await expect(panel).toContainText("fast-2-layer on F.Cu, B.Cu finished: 5 connections routed, 0 left");
  await expect(panel.locator('[data-route="keep"]')).toHaveCount(0); // no keep/discard for a run that ended by itself
  expect((await pcb(page, "unrouted.kicad_pcb")).tracks).toHaveLength(0); // nothing on the board yet
  await panel.locator('[data-route="apply"]').click();
  await expect(panel).toContainText("Applied to the board");
  await expect.poll(async () => (await pcb(page, "unrouted.kicad_pcb")).tracks.length).toBe(13);
  await page.locator('[data-ws="pcb"] [data-act="undo"]').click();
  await expect.poll(async () => (await pcb(page, "unrouted.kicad_pcb")).tracks.length).toBe(0);
  // a second run, stopped: exactly keep or discard, keep gives the ghost
  await panel.locator('[data-route="start"]').click();
  await expect(panel.locator(".rt-log")).toContainText("standin: pass 1 of 4");
  // a page opened mid-run shows the run and its lines so far
  await page.reload();
  await page.locator('[data-ws="pcb"] [data-act="autoroute"]').click();
  await expect(panel.locator(".rt-state")).toHaveText("routing…");
  await expect(panel.locator(".rt-log")).toContainText("standin: pass 1 of 4");
  await panel.locator('[data-route="stop"]').click();
  await expect(panel.locator(".rt-state")).toHaveText("stopped — keep or discard", { timeout: 30_000 });
  await expect(panel.locator(".rt-acts button")).toHaveText(["Keep the partial result", "Discard"]);
  await expect(panel.locator('[data-route="start"]')).toBeDisabled();
  await panel.locator('[data-route="keep"]').click();
  await expect(panel).toContainText("5 connections routed, 0 left");
  await expect(panel.locator('[data-route="apply"]')).toBeVisible();
  await panel.locator('[data-route="dismiss"]').click();
  await expect(panel).toContainText("Dismissed: the board is unchanged");
  expect((await pcb(page, "unrouted.kicad_pcb")).tracks).toHaveLength(0);
  // a refused start shows the server's message
  await page.route("**/api/v1/pcb/autoroute/start", (r) => r.fulfill({ status: 409, json: { ok: false, reason: "an autoroute run is already active for unrouted.kicad_pcb" } }));
  await panel.locator('[data-route="start"]').click();
  await expect(panel.locator(".rt-msg.bad")).toHaveText("an autoroute run is already active for unrouted.kicad_pcb");
});
