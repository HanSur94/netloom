// App shell: workspaces, keys, theme, find, parts drawer, panels, agents.

import { readFileSync } from "node:fs";
import { at, click, expect, open, sch, symbol, test } from "./helpers";

test("switches workspaces by button and by key, and keeps the view in the URL", async ({ page }) => {
  await open(page, "sch");
  await expect(page.locator("#project")).not.toHaveText("—");
  for (const [view, key] of [["pcb", "2"], ["3d", "3"], ["sim", "4"], ["sch", "1"]] as const) {
    await page.locator("body").press(key);
    await expect(page.locator(`#views [data-view="${view}"]`)).toHaveClass(/sel/);
    await expect(page.locator(`[data-ws="${view}"]`)).toBeVisible();
    expect(new URL(page.url()).searchParams.get("view")).toBe(view);
  }
  await page.locator('#views [data-view="pcb"]').click();
  await expect(page.locator('[data-ws="pcb"]')).toBeVisible();
  await expect(page.locator('[data-ws="sch"]')).toBeHidden();
  // the design-file picker lists the board while the PCB is active
  await expect(page.locator("#file")).toHaveValue("rc_led.kicad_pcb");
});

test("theme cycles auto / light / dark and is remembered", async ({ page }) => {
  await open(page, "sch");
  const btn = page.locator("#theme");
  const seen = new Set<string>();
  for (let i = 0; i < 3; i++) {
    await btn.click();
    seen.add((await btn.textContent())!.trim());
  }
  expect(seen.size).toBe(3);
  // land on dark, reload, still dark
  for (let i = 0; i < 3 && !(await btn.textContent())!.includes("Dark"); i++) await btn.click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  for (let i = 0; i < 3 && !(await btn.textContent())!.includes("Light"); i++) await btn.click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
});

test("find searches the whole project, lists hits and jumps to them", async ({ page }) => {
  await open(page, "sch");
  const input = page.locator("#find-input");
  const list = page.locator("#find-results");
  await page.locator("body").press("/");
  await expect(input).toBeFocused();
  // a reference: the part in the schematic and the footprint on the board
  await input.fill("R1");
  await expect(list).toBeVisible();
  await expect(list.locator(".fr-row").first()).toContainText("rc_led.kicad_sch");
  await expect(list.locator(".fr-row", { hasText: "rc_led.kicad_pcb" })).toHaveCount(1);
  await input.press("Enter");
  await expect(page.locator('[data-ws="sch"] .inspector h2')).toHaveText("R1");
  // ↓ walks the hits; picking the board hit opens the PCB with the footprint selected
  await input.fill("R1");
  await expect(list.locator(".fr-row").first()).toHaveClass(/sel/);
  await input.press("ArrowDown");
  await expect(list.locator(".fr-row").nth(1)).toHaveClass(/sel/);
  await list.locator(".fr-row", { hasText: "rc_led.kicad_pcb" }).click();
  await expect(page.locator('#views [data-view="pcb"]')).toHaveClass(/sel/);
  await expect(page.locator('[data-ws="pcb"] .inspector h2')).toHaveText("R1");
  // values and nets, partial words
  await input.fill("100n");
  await expect(list.locator(".fr-row").first()).toContainText("C1");
  await input.fill("led a");
  await expect(list.locator(".fr-row").first()).toContainText("LED_A");
  await list.locator(".fr-row").first().click();
  await expect(page.locator("#st-hint")).toContainText("net LED_A");
  // nothing
  await input.fill("NO_SUCH_THING");
  await expect(list).toContainText("no match");
  await input.press("Enter");
  await expect(page.locator("#toast")).toContainText("nothing named");
  await input.press("Escape");
  await expect(list).toBeHidden();
});

test("the inspector stays visible and folds away on request (remembered)", async ({ page }) => {
  await open(page, "sch");
  const insp = page.locator('[data-ws="sch"] .inspector');
  await expect(insp).toBeVisible();
  await expect(insp).toContainText("Click a part");
  // select, then deselect with Esc: the panel shows the summary, not nothing
  await insp.locator('[data-ref="C1"]').click();
  await expect(insp.locator("h2")).toHaveText("C1");
  await page.locator("body").press("Escape");
  await expect(insp).toContainText("Click a part");
  // the Properties tab folds the docked column away; the canvas gets the width
  const canvas = page.locator('[data-ws="sch"] canvas');
  const w0 = (await canvas.boundingBox())!.width;
  const toggle = page.locator("#dock-props");
  await expect(toggle).toHaveClass(/sel/);
  await toggle.click();
  await expect(insp).toBeHidden();
  await expect(toggle).not.toHaveClass(/sel/);
  expect((await canvas.boundingBox())!.width).toBeGreaterThan(w0 + 250);
  await page.reload();
  await expect(page.locator('[data-ws="sch"] .inspector')).toBeHidden();
  await page.locator("#dock-props").click();
  await expect(page.locator('[data-ws="sch"] .inspector')).toBeVisible();
});

test("parts drawer searches the KiCad libraries and starts placement", async ({ page }) => {
  await open(page, "sch");
  const before = (await sch(page)).symbols.length;
  await page.locator("body").press("a");
  const drawer = page.locator("#parts");
  await expect(drawer).toBeVisible();
  await page.locator("body").press("Escape");
  await page.locator("#parts-btn").click();
  await expect(drawer).toBeVisible();
  await drawer.locator('[data-src="kicad"]').click();
  await drawer.locator(".pd-search input").fill("R_Small");
  await drawer.locator(".pd-search button").click();
  const row = drawer.locator(".pd-row", { hasText: "Device:R_Small" }).first();
  await expect(row).toBeVisible();
  await row.locator("[data-add]").click();
  await expect(drawer).toBeHidden();
  await expect(page.locator("#st-hint")).toContainText("place Device:R_Small");
  // drop it on empty canvas (bottom-left, clear of the drawing)
  const canvas = (await page.locator('[data-ws="sch"] canvas').boundingBox())!;
  await page.mouse.click(canvas.x + 80, canvas.y + canvas.height - 80);
  await expect.poll(async () => (await sch(page)).symbols.length).toBe(before + 1);
  const doc = await sch(page);
  const placed = doc.symbols.find((s: { lib_id: string }) => s.lib_id === "Device:R_Small");
  expect(placed.ref).toMatch(/^R\d+$/);
});

test("an agent's edit flies its cursor in and lands in the activity feed", async ({ page }) => {
  await open(page, "sch");
  const c1 = symbol(await sch(page), "C1");
  await page.request.post("/api/v1/presence", { data: { actor: "Hermes", file: "rc_led.kicad_sch", at: c1.at, note: "checking C1" } });
  // one agent, one cursor: the agent's pointer shows what any agent actor does
  const cursor = page.locator(".agent-cursor.agent-pointer");
  await expect(page.locator(".agent-cursor")).toHaveCount(1);
  await expect(cursor).toBeVisible();
  await expect(cursor).toContainText("checking C1");
  const out = await page.request.post("/api/v1/sch/commands", {
    data: { file: "rc_led.kicad_sch", actor: "Hermes", commands: [{ op: "move-symbol", uuid: c1.uuid, at: [c1.at[0] + 2.54, c1.at[1]] }] },
  });
  expect(out.ok()).toBe(true);
  // the edit is a row of the Agent activity tab; the status bar counts it until it is looked at
  await expect(page.locator("#activity-btn")).toHaveText("Activity 1");
  await expect(page.locator("#bottom")).toBeHidden();
  await page.locator("#activity-btn").click();
  await expect(page.locator("#activity .act-row")).toContainText("Hermes");
  await expect(page.locator("#activity-btn")).toHaveText("Activity");
  await page.locator("#bottom [data-bottom-close]").click();
  // the cursor sits near the change
  const [x, y] = await at(page, "sch", [c1.at[0] + 2.54, c1.at[1]]);
  const box = (await cursor.boundingBox())!;
  expect(Math.hypot(box.x - x, box.y - y)).toBeLessThan(250);
  await page.request.post("/api/v1/sch/commands", { data: { file: "rc_led.kicad_sch", commands: [{ op: "undo" }] } });
});

test("Ctrl+K / ⌘K opens the find box from anywhere; drc then Enter runs DRC", async ({ page }) => {
  await open(page, "pcb", "rc_led.kicad_pcb");
  const input = page.locator("#find-input");
  await expect(input).toHaveAttribute("title", /^Find a part, net or command \((⌘K|Ctrl\+K), or \/ outside a text field\)$/);
  await page.locator("body").press("ControlOrMeta+k");
  await expect(input).toBeFocused();
  await input.fill("R1");
  await input.press("Escape");
  // the earlier text comes back selected
  await page.locator("body").press("ControlOrMeta+k");
  await expect(input).toBeFocused();
  expect(await input.evaluate((el: HTMLInputElement) => el.selectionStart === 0 && el.selectionEnd === el.value.length && el.value.length > 0)).toBe(true);
  await input.press("Escape");
  await input.blur();
  await page.locator("body").press("ControlOrMeta+k");
  await page.keyboard.type("drc");
  await page.keyboard.press("Enter");
  await expect(page.locator('#views [data-view="pcb"]')).toHaveClass(/sel/);
  await expect(page.locator('#bottom .checks[data-for="pcb"]')).toContainText(/errors/, { timeout: 30_000 });
  // '/' still works outside a field
  await input.blur();
  await page.locator("body").press("/");
  await expect(input).toBeFocused();
});

test("Ctrl+K / ⌘K reaches the find box from the chat composer and the parts search, but not under a dialog", async ({ page }) => {
  await open(page, "sch");
  const input = page.locator("#find-input");
  await page.locator("#chat-btn").click();
  const composer = page.locator("#chat .ch-text");
  await composer.click();
  await expect(composer).toBeFocused();
  await page.keyboard.press("ControlOrMeta+k");
  await expect(input).toBeFocused();
  await page.locator("#chat [data-close]").click();
  await page.locator("#parts-btn").click();
  const search = page.locator("#parts .pd-search input");
  await search.click();
  await expect(search).toBeFocused();
  await page.keyboard.press("ControlOrMeta+k");
  await expect(input).toBeFocused();
  // a dialog keeps its focus
  await page.locator("#settings-btn").click();
  await expect(page.locator("#settings")).toBeVisible();
  const field = page.locator('#settings input[name="model"]');
  await field.click();
  await page.keyboard.press("ControlOrMeta+k");
  await expect(field).toBeFocused();
  await expect(input).not.toBeFocused();
});

test("settings dialog saves the agent config and never echoes the key", async ({ page }) => {
  await open(page, "pcb");
  await page.locator("#settings-btn").click();
  await expect(page.locator("#settings")).toBeVisible();
  await page.locator('#settings input[name="model"]').fill("deepseek-chat");
  await page.locator('#settings input[name="base_url"]').fill("https://api.deepseek.com/v1");
  await page.locator('#settings input[name="key"]').fill("sk-e2e-abcdefgh1234");
  await page.locator('#settings [data-act="save"]').click();
  await expect(page.locator("#settings [data-note]")).toContainText(/saved/i);
  const st = await page.evaluate(() => fetch("/api/v1/settings").then((r) => r.json()));
  expect(st.key_set).toBe(true);
  expect(st.key_hint).toBe("…1234");
  expect(JSON.stringify(st)).not.toContain("sk-e2e-abcdefgh1234");
  await page.keyboard.press("Escape");
  await expect(page.locator("#settings")).toBeHidden();
  await page.locator("body").press("b");           // the editor takes keys again
  await expect(page.locator('[data-ws="pcb"] [data-shape="rect"]')).toHaveClass(/sel/);
});

test("settings: a provider brings its preset, Claude needs no key", async ({ page }) => {
  await open(page, "pcb");
  await page.locator("#settings-btn").click();
  const dlg = page.locator("#settings");
  await dlg.locator('select[name="provider"]').selectOption("openrouter");
  await expect(dlg.locator('input[name="base_url"]')).toHaveValue("https://openrouter.ai/api/v1");
  await expect(dlg.locator('input[name="model"]')).not.toHaveValue("");
  await expect(dlg.locator('input[name="key"]')).toBeVisible();
  await dlg.locator('select[name="provider"]').selectOption("claude");
  await expect(dlg.locator('input[name="key"]')).toBeHidden();
  await expect(dlg.locator('select[name="harness"]')).toBeHidden();
  await dlg.locator('input[name="claude_model"]').fill("sonnet");
  await dlg.locator('[data-act="save"]').click();
  await expect(dlg.locator("[data-note]")).toContainText(/saved/i);
  let st = await page.evaluate(() => fetch("/api/v1/settings").then((r) => r.json()));
  expect([st.provider, st.harness, st.claude_model]).toEqual(["claude", "claude", "sonnet"]);
  await dlg.locator('select[name="provider"]').selectOption("deepseek");
  await dlg.locator('[data-act="save"]').click();
  await expect(dlg.locator("[data-note]")).toContainText(/saved/i);
  st = await page.evaluate(() => fetch("/api/v1/settings").then((r) => r.json()));
  expect([st.provider, st.harness]).toEqual(["deepseek", "native"]);
  await page.keyboard.press("Escape");
});

test("panels dock around the canvas: nothing lies over it, one side tab at a time", async ({ page }) => {
  await open(page, "pcb");
  const ws = '[data-ws="pcb"]';
  const box = async (sel: string) => (await page.locator(sel).boundingBox())!;
  await page.locator(`${ws} [data-act="drc"]`).click();
  await expect(page.locator('#bottom .checks[data-for="pcb"]')).toContainText(/errors/, { timeout: 30_000 });
  const canvas = await box(`${ws} canvas`);
  const bar = await box(`${ws} .toolbar`);
  const dock = await box(`${ws} .dock-col`);
  const checks = await box("#bottom");
  const status = await box("footer.status");
  expect(checks.x + checks.width).toBeLessThanOrEqual(dock.x + 0.5); // the panel ends where the dock starts
  expect(dock.y + dock.height).toBeGreaterThan(checks.y + checks.height - 0.5); // and the dock runs past it
  expect(checks.y + checks.height).toBeLessThanOrEqual(status.y + 0.5);
  const layers = await box(`${ws} .layers`);
  expect(bar.y + bar.height).toBeLessThanOrEqual(canvas.y + 0.5);
  expect(canvas.x + canvas.width).toBeLessThanOrEqual(dock.x + 0.5);
  expect(canvas.y + canvas.height).toBeLessThanOrEqual(checks.y + 0.5);
  expect(layers.x).toBeGreaterThanOrEqual(dock.x); // the layer list sits in the dock, under the inspector
  expect(canvas.width).toBeGreaterThan(300);
  expect(canvas.height).toBeGreaterThan(150);

  // Agent and Parts take the same column instead of covering the canvas
  await page.locator("#chat-btn").click();
  await expect(page.locator("#chat")).toBeVisible();
  await expect(page.locator("#chat-btn")).toHaveClass(/sel/);
  await expect(page.locator("#dock-props")).not.toHaveClass(/sel/);
  expect((await box("#chat")).x).toBeGreaterThanOrEqual(canvas.x + canvas.width - 0.5);
  await page.locator("#parts-btn").click();
  await expect(page.locator("#parts")).toBeVisible();
  await expect(page.locator("#chat")).toBeHidden();
  await expect(page.locator("#parts-btn")).toHaveClass(/sel/);
  await page.locator("#dock-props").click();
  await expect(page.locator("#parts")).toBeHidden();
  await expect(page.locator(`${ws} .inspector`)).toBeVisible();
  await expect(page.locator("#dock-props")).toHaveClass(/sel/);
  expect((await box(`${ws} canvas`)).width).toBeCloseTo(canvas.width, 0);
});

test("a click lands where the canvas is, below the docked toolbar", async ({ page }) => {
  await open(page, "sch");
  const doc = await sch(page);
  const r1 = symbol(doc, "R1");
  await click(page, "sch", r1.at);
  await expect(page.locator('[data-ws="sch"] .inspector h2')).toHaveText("R1");
});

test("the zoom pill sits on the canvas and zooms in and out; tool buttons keep an accessible name", async ({ page }) => {
  await open(page, "sch");
  const zoom = page.locator("#st-zoom");
  await expect(zoom).toHaveText(/^\d+%$/);
  const z0 = await zoom.textContent();
  // on the canvas, in its lower right corner; no longer in the status bar
  await expect(page.locator("footer.status #zoomctl")).toHaveCount(0);
  const canvas = (await page.locator('[data-ws="sch"] canvas').boundingBox())!;
  const pill = (await page.locator("#zoomctl").boundingBox())!;
  expect(pill.x).toBeGreaterThan(canvas.x + canvas.width / 2);
  expect(pill.x + pill.width).toBeLessThanOrEqual(canvas.x + canvas.width);
  expect(pill.y).toBeGreaterThan(canvas.y + canvas.height / 2);
  expect(pill.y + pill.height).toBeLessThanOrEqual(canvas.y + canvas.height);
  await page.locator("#zoom-in").click();
  await expect(zoom).not.toHaveText(z0!);
  await page.locator("#zoom-out").click();
  await expect(zoom).toHaveText(z0!);
  const wire = page.locator('[data-ws="sch"] [data-tool="wire"]');
  await expect(wire).toHaveAccessibleName("Wire");
  await expect(wire.locator("svg")).toBeVisible();
  await expect(page.locator('[data-ws="sch"] [data-act="undo"]')).toHaveAccessibleName("Undo");
  // the pill follows the view in front and shows that view's zoom
  await page.locator('#views [data-view="pcb"]').click();
  await expect(page.locator('[data-ws="pcb"] #zoomctl')).toBeVisible();
  await expect(zoom).toHaveText(/^\d+%$/);
  await page.locator('#views [data-view="3d"]').click(); // the 3D view has its own Fit
  await expect(page.locator("#zoomctl")).toBeHidden();
  await page.locator('#views [data-view="sch"]').click();
  await expect(page.locator('[data-ws="sch"] #zoomctl')).toBeVisible();
  await expect(zoom).toHaveText(z0!);
});

test("the command menu lists every command with its shortcut and runs them", async ({ page }) => {
  await open(page, "sch");
  const btn = page.locator("#menu-btn");
  const menu = page.locator("#menu");
  await btn.click();
  await expect(menu).toBeVisible();
  await expect(btn).toHaveAttribute("aria-expanded", "true");
  await expect(menu.getByRole("menuitem", { name: /Wire/ })).toContainText("W");
  await page.keyboard.press("Escape"); // the menu owns the keys: Esc closes it, nothing else happens
  await expect(menu).toBeHidden();
  await btn.click();
  await menu.getByRole("menuitem", { name: /Wire/ }).click();
  await expect(menu).toBeHidden();
  await expect(page.locator('[data-ws="sch"] [data-tool="wire"]')).toHaveClass(/sel/);
  await page.locator("body").press("Escape");
  await btn.click();
  await menu.getByRole("menuitem", { name: "Run DRC" }).click();
  await expect(page.locator('#views [data-view="pcb"]')).toHaveClass(/sel/);
  await expect(page.locator('#bottom .checks[data-for="pcb"]')).toContainText(/errors/, { timeout: 30_000 });
  await btn.click();
  await page.locator('[data-ws="pcb"] canvas').click({ position: { x: 5, y: 5 } }); // a click elsewhere closes it
  await expect(menu).toBeHidden();
});

const QUOTE = "https://fab.example/quote";

async function quoteMenu(page: import("@playwright/test").Page, pkg: { zip: string | null; quote_url: string }) {
  const sends: string[] = [];
  const hits = { package: 0 };
  await page.route("**/api/v1/fab/package*", (r) => {
    hits.package++;
    return r.fulfill({ json: { ok: true, board: "rc_led.kicad_pcb", ...pkg } });
  });
  await page.route("**/api/v1/fab/send-to-quote", (r) => {
    sends.push(r.request().postData() ?? "");
    return r.fulfill({ json: { ok: true, revealed: "fab/rc_led-fab.zip", opened: QUOTE } });
  });
  await open(page, "sch");
  await page.locator("#menu-btn").click();
  return { sends, hits, item: page.locator("#menu").getByRole("menuitem", { name: /Send fab package/ }) };
}

test("the fab quote entry is disabled with a reason until there is a ZIP and a URL", async ({ page }) => {
  const { sends, item } = await quoteMenu(page, { zip: null, quote_url: QUOTE });
  await expect(item).toBeDisabled();
  await expect(item).toContainText("generate the fab package first");
  await item.click({ force: true });
  await expect(page.locator("#fab-quote")).toBeHidden();
  expect(sends).toEqual([]);
});

test("an open menu asks for the fab package a bounded number of times", async ({ page }) => {
  const { hits, item } = await quoteMenu(page, { zip: "fab/rc_led-fab.zip", quote_url: QUOTE });
  await expect(item).toBeEnabled();
  await page.waitForTimeout(500);
  expect(hits.package).toBeLessThanOrEqual(2);
  const n = hits.package;
  await page.waitForTimeout(500);
  expect(hits.package).toBe(n);
});

test("the fab quote entry points to Settings when no URL is set", async ({ page }) => {
  const { item } = await quoteMenu(page, { zip: "fab/rc_led-fab.zip", quote_url: "" });
  await expect(item).toBeDisabled();
  await expect(item).toContainText("Settings");
});

test("the fab quote confirmation names the ZIP and URL; cancel sends nothing, confirm sends once", async ({ page }) => {
  const { sends, item } = await quoteMenu(page, { zip: "fab/rc_led-fab.zip", quote_url: QUOTE });
  await expect(item).toBeEnabled();
  await item.click();
  const dlg = page.locator("#fab-quote");
  await expect(dlg).toBeVisible();
  await expect(dlg).toContainText("rc_led-fab.zip");
  await expect(dlg).toContainText(QUOTE);
  await expect(dlg).toContainText("Nothing is uploaded");
  await page.keyboard.press("Escape");
  await expect(dlg).toBeHidden();
  expect(sends).toEqual([]);
  await page.locator("#menu-btn").click();
  await item.click();
  await dlg.getByRole("button", { name: "Cancel" }).click();
  await expect(dlg).toBeHidden();
  expect(sends).toEqual([]);
  await page.locator("#menu-btn").click();
  await item.click();
  await dlg.locator('[data-act="confirm"]').click();
  await expect(dlg).toBeHidden();
  await expect(page.locator("#toast")).toContainText("rc_led-fab.zip");
  expect(sends).toHaveLength(1);
});

test("the Design pane lists parts and nets and shows them in the editor", async ({ page }) => {
  await open(page, "sch");
  const nav = page.locator("#nav");
  await nav.locator('[data-nav="design"]').click();
  const design = nav.locator(".nav-design");
  await expect(design.locator('[data-show="R1"]')).toBeVisible();
  await expect(design.locator('[data-show="#PWR01"]')).toHaveCount(0); // power symbols are not parts
  await design.locator('[data-show="C1"]').click();
  await expect(page.locator('[data-ws="sch"] .inspector h2')).toHaveText("C1");
  await expect(design.locator('[data-show="C1"]')).toHaveClass(/sel/);
  const doc = await sch(page);
  const net = doc.nets.find((n: { name: string; pins: [string, string][] }) => n.name && n.pins.some(([r]) => !r.startsWith("#")));
  await design.locator(`[data-show="${net.name}"]`).click();
  await expect(design.locator(`[data-show="${net.name}"]`)).toHaveClass(/sel/);
  // remembered, and it follows the editor in front
  await page.reload();
  await expect(page.locator('#nav [data-nav="design"]')).toHaveClass(/sel/);
  await page.locator("body").press("2");
  await expect(page.locator('#nav .nav-design [data-show="R1"]')).toBeVisible();
  await page.locator('#nav .nav-design [data-show="D1"]').click();
  await expect(page.locator('[data-ws="pcb"] .inspector h2')).toHaveText("D1");
  await page.locator("body").press("3");
  await expect(page.locator("#nav .nav-design")).toContainText("Nothing open yet");
  await expect(page.locator("#nav .nav-design")).not.toContainText("to list its parts and nets");
  await page.locator('#nav [data-nav="project"]').click();
  await expect(page.locator("#nav .nav-files")).toBeVisible();
});

test("the bill of materials groups the schematic's parts and jumps to one", async ({ page }) => {
  await open(page, "pcb");
  await page.locator("#menu-btn").click();
  await page.locator("#menu").getByRole("menuitem", { name: "Bill of materials" }).click();
  const bom = page.locator("#bom");
  await expect(bom).toBeVisible();
  const doc = await sch(page);
  const parts = new Set(doc.symbols.filter((s: { power: boolean; in_bom: boolean }) => !s.power && s.in_bom).map((s: { ref: string }) => s.ref));
  await expect(bom.locator("[data-bom-ref]")).toHaveCount(parts.size);
  await expect(bom.locator(".bom-meta")).toContainText(`${parts.size} parts`);
  await expect(bom.locator("thead")).toContainText("Footprint");
  // keys stay in the dialog: "2" does not switch the editor behind it
  await page.keyboard.press("1");
  await expect(page.locator('#views [data-view="pcb"]')).toHaveClass(/sel/);
  await bom.locator('[data-bom-ref="R1"]').click();
  await expect(bom).toBeHidden();
  await expect(page.locator('#views [data-view="sch"]')).toHaveClass(/sel/);
  await expect(page.locator('[data-ws="sch"] .inspector h2')).toHaveText("R1");
  await page.locator("#menu-btn").click();
  await page.locator("#menu").getByRole("menuitem", { name: "Bill of materials" }).click();
  await page.keyboard.press("Escape");
  await expect(bom).toBeHidden();
});

test("History is a tab of the left pane: the open file's versions and the project's git state", async ({ page }) => {
  await open(page, "sch");
  await expect(page.locator("#history-btn")).toHaveCount(0); // it left the right-hand dock
  await expect(page.locator("#dock-tabs button")).toHaveCount(3);
  const tab = page.locator('#nav [data-nav="history"]');
  await tab.click();
  await expect(tab).toHaveClass(/sel/);
  const pane = page.locator("#nav .nav-history");
  await expect(pane).toBeVisible();
  // it sits left of the canvas, and the dock on the right keeps its own tab
  const canvas = (await page.locator('[data-ws="sch"] canvas').boundingBox())!;
  const box = (await pane.boundingBox())!;
  expect(box.x + box.width).toBeLessThanOrEqual(canvas.x + 0.5);
  await expect(pane.locator(".nav-sec").first()).toContainText("Versions: rc_led.kicad_sch");
  await expect(pane.locator(".nav-sec").nth(1)).toContainText("Git");
  const status = await (await page.request.get("/api/v1/git/status")).json();
  if (status.repo) {
    await expect(pane.locator("select[name=branch]")).toHaveValue(status.branch);
    await expect(pane.locator("[data-group=staged]")).toBeVisible();
    await expect(pane.locator("[data-group=unstaged]")).toBeVisible();
  } else {
    await expect(pane).toContainText("not a git repository yet");
    await expect(pane.getByRole("button", { name: "Initialise repository" })).toBeVisible();
  }
  // History and the Agent show side by side; the tab is remembered over a reload
  await page.locator("#chat-btn").click();
  await expect(page.locator("#chat")).toBeVisible();
  await expect(pane).toBeVisible();
  await page.reload();
  await expect(page.locator("#live")).toContainText("live");
  await expect(page.locator("#nav .nav-history .nav-sec").first()).toContainText("Versions");
  // the menu opens and leaves it
  await page.locator('#nav [data-nav="project"]').click();
  await expect(pane).toBeHidden();
  await page.locator("#menu-btn").click();
  await page.locator("#menu").getByRole("menuitem", { name: "Version history and git" }).click();
  await expect(pane).toBeVisible();
  await page.locator('#nav [data-nav="project"]').click();
});

test("the three dock tabs fit the narrower dock: the stage never scrolls sideways", async ({ page }) => {
  await page.setViewportSize({ width: 1100, height: 760 });
  await open(page, "pcb");
  const stage = page.locator("#stage");
  for (const id of ["#parts-btn", "#chat-btn"]) {
    await page.locator(id).click();
    await expect(page.locator(id)).toHaveClass(/sel/);
    const m = await stage.evaluate((el) => {
      const tabs = el.querySelector("#dock-tabs")!.getBoundingClientRect();
      const last = el.querySelector("#chat-btn")!.getBoundingClientRect();
      const edge = el.getBoundingClientRect().right;
      // what sticks out, for the failure message
      const over = [...el.querySelectorAll<HTMLElement>("*")]
        .filter((e) => e.getBoundingClientRect().width > 0 && e.getBoundingClientRect().right > edge + 0.5)
        .slice(0, 6)
        .map((e) => `${e.tagName.toLowerCase()}${e.id ? `#${e.id}` : ""}.${String(e.className).split(" ")[0]} "${(e.textContent || "").trim().slice(0, 30)}"`);
      return { wider: el.scrollWidth - el.clientWidth, left: el.scrollLeft, out: last.right - tabs.right, over };
    });
    expect(m.wider, `${id}: content wider than the stage: ${m.over.join(", ")}`).toBe(0);
    expect(m.left, `${id}: stage scrolled sideways`).toBe(0);
    expect(m.out, `${id}: last tab sticks out of the dock`).toBeLessThanOrEqual(0);
  }
  await page.locator("body").press("Escape");
});

test("the log keeps what the toasts said; it is a tab of the bottom panel above the status bar", async ({ page }) => {
  await open(page, "sch");
  const btn = page.locator("#log-btn");
  const log = page.locator("#log");
  const panel = page.locator("#bottom");
  await expect(panel).toBeHidden();
  await expect(log).toBeHidden();
  await btn.click();
  await expect(log).toContainText("Nothing yet");
  await expect(btn).toHaveAttribute("aria-expanded", "true");
  await expect(panel.locator('[data-bottom="log"]')).toHaveAttribute("aria-selected", "true");
  // the tabs switch what the panel shows; the status bar buttons follow
  await panel.locator('[data-bottom="checks"]').click();
  await expect(log).toBeHidden();
  await expect(panel.locator('[data-pane="checks"]')).toContainText("Run ERC");
  await expect(page.locator("#checks-btn")).toHaveAttribute("aria-expanded", "true");
  await expect(btn).toHaveAttribute("aria-expanded", "false");
  await panel.locator('[data-bottom="activity"]').click();
  await expect(panel.locator('[data-pane="activity"]')).toContainText("Nothing yet");
  await page.locator("#activity-btn").click(); // the button of the tab in view closes the panel
  await expect(panel).toBeHidden();
  await btn.click();
  await expect(log).toBeVisible();
  await panel.locator("[data-bottom-close]").click();
  await expect(panel).toBeHidden();
  await expect(log).toBeHidden();
  // highlighting a net toasts its pin count: the toast goes, the log keeps it
  await page.locator('#nav [data-nav="design"]').click();
  const doc = await sch(page);
  const net = doc.nets.find((n: { name: string; pins: [string, string][] }) => n.name && n.pins.some(([r]) => !r.startsWith("#")));
  await page.locator(`#nav .nav-design [data-show="${net.name}"]`).click();
  await expect(btn).toHaveText("Log 1");
  const canvas = page.locator('[data-ws="sch"] canvas');
  const h0 = (await canvas.boundingBox())!.height;
  await btn.click();
  await expect(log.locator(".log-row")).toContainText(`net ${net.name}`);
  expect((await canvas.boundingBox())!.height).toBeLessThan(h0); // docked: the canvas gives it room
  const lb = (await log.boundingBox())!;
  const sb = (await page.locator("footer.status").boundingBox())!;
  expect(lb.y + lb.height).toBeLessThanOrEqual(sb.y + 0.5);
  await log.locator("[data-clear]").click();
  await expect(btn).toHaveText("Log");
  await page.locator('#nav [data-nav="project"]').click();
});

test("pointers live in one window-wide click-through layer above dock and dialogs", async ({ page }) => {
  await open(page, "sch");
  const c1 = symbol(await sch(page), "C1");
  for (const actor of ["Hermes", "Iris"]) {
    await page.request.post("/api/v1/presence", { data: { actor, file: "rc_led.kicad_sch", at: c1.at, note: "n" } });
  }
  const cursors = page.locator("#presence .agent-cursor");
  await expect(cursors).toHaveCount(1); // both are the agent: one pointer
  await expect(page.locator("#presence")).toHaveCount(1);
  await expect(page.locator("#stage #presence")).toHaveCount(0);
  expect(await page.evaluate(() => document.getElementById("presence")!.parentElement === document.body)).toBe(true);
  const info = await page.evaluate(() => {
    const l = document.getElementById("presence")!;
    return {
      layerPe: getComputedStyle(l).pointerEvents,
      cur: [...l.querySelectorAll(".agent-cursor")].map((c) => getComputedStyle(c).pointerEvents + c.getAttribute("aria-hidden")),
      aria: l.getAttribute("aria-hidden"),
      z: Number(getComputedStyle(l).zIndex),
    };
  });
  expect(info.layerPe).toBe("none");
  expect(info.cur).toEqual(["nonetrue"]);
  expect(info.aria).toBe("true");
  expect(info.z).toBeGreaterThan(60); // dialogs 40-41, command menu 60
  await expect(cursors.first().locator(".agent-tag")).toHaveText("n");
});

test("find also offers Netloom's commands: New project opens from the find box", async ({ page }) => {
  await open(page, "sch");
  const input = page.locator("#find-input");
  const list = page.locator("#find-results");
  await expect(input).toHaveAttribute("placeholder", "Find a part, net or command…");
  await input.fill("new proj");
  const row = list.locator(".fr-row.fr-cmd", { hasText: "New project" });
  await expect(row).toBeVisible();
  await expect(row).toContainText("command");
  await expect(list.locator(".fr-row").first()).toHaveClass(/fr-cmd/);
  await input.press("Enter");
  await expect(page.locator("#welcome")).toBeVisible();
  await expect(input).toHaveValue("");
  // a part name still lists the project's objects, and a view opens by name
  await page.goto("/?view=sch");
  await expect(page.locator("#live")).toContainText("live");
  await input.fill("R1");
  await expect(list.locator(".fr-row:not(.fr-cmd)").first()).toContainText("rc_led.kicad_sch");
  await input.fill("pcb");
  await list.locator(".fr-row.fr-cmd", { hasText: /^command\s*PCB/ }).click();
  await expect(page.locator('#views [data-view="pcb"]')).toHaveClass(/sel/);
});

test("the top bar always says whether the agent works or is idle", async ({ page }) => {
  await open(page, "sch");
  const chip = page.locator("#agent-strip");
  await expect(chip).toBeVisible();
  await expect(chip).toHaveText("agent idle");
  // it sits next to the live chip
  const a = (await chip.boundingBox())!;
  const live = (await page.locator("#live").boundingBox())!;
  expect(Math.abs(a.x + a.width - live.x)).toBeLessThan(24);
  // a running turn (from the chat state) keeps it on "working" for as long as the turn runs
  await page.route("**/api/v1/chat?*", async (route) => {
    const res = await route.fetch();
    const body = await res.json();
    await route.fulfill({ response: res, json: { ...body, turns: { [body.channel]: "running" } } });
  });
  await page.locator("#chat-btn").click();
  await expect(chip).toHaveText("agent: working");
  await page.unroute("**/api/v1/chat?*");
  await page.locator("#chat .ch-new").click();
  await expect(chip).toHaveText("agent idle");
});

test("Enter in the find box acts on the text in the field, not on the hits of an earlier text", async ({ page }) => {
  await open(page, "sch");
  const input = page.locator("#find-input");
  await input.fill("C1");
  await expect(page.locator("#find-results .fr-row").first()).toContainText("C1");
  // type on and press Enter before the next search has run
  await input.pressSequentially("zz", { delay: 0 });
  await input.press("Enter");
  await expect(page.locator("#toast")).toContainText("nothing named “C1zz”");
  await expect(page.locator('[data-ws="sch"] .inspector h2')).not.toHaveText("C1");
});

test("settings Appearance: theme and accent apply at once, follow the toolbar and survive a reload", async ({ page }) => {
  await open(page, "sch");
  await page.locator("#settings-btn").click();
  const ap = page.locator("#settings fieldset").first();
  await expect(ap.locator("legend")).toHaveText("Appearance");
  const swatches = ap.locator("[data-swatch]");
  await expect(swatches).toHaveCount(6);
  await expect(swatches.first()).toContainText("Default");
  await expect(swatches.first()).toHaveAttribute("aria-pressed", "true");
  const accent = () => page.evaluate(() => document.documentElement.style.getPropertyValue("--accent"));
  // theme: dialog -> toolbar label, toolbar -> dialog
  await ap.getByRole("button", { name: "Dark", exact: true }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(page.locator("#theme")).toContainText("Dark");
  await page.locator("#theme").dispatchEvent("click");
  await expect(page.locator("#theme")).toContainText("Auto");
  await expect(ap.getByRole("button", { name: "Auto", exact: true })).toHaveAttribute("aria-pressed", "true");
  await ap.getByRole("button", { name: "Light", exact: true }).click();
  // accent: a preset applies across the app and is kept over a theme switch and a reload
  await swatches.nth(1).click();
  await expect(swatches.nth(1)).toHaveAttribute("aria-pressed", "true");
  await expect(swatches.first()).toHaveAttribute("aria-pressed", "false");
  const teal = await accent();
  expect(teal).toMatch(/^#[0-9a-f]{6}$/);
  await ap.getByRole("button", { name: "Dark", exact: true }).click();
  expect(await accent()).toBe(teal);
  await page.reload();
  expect(await accent()).toBe(teal);
  // a custom colour marks no swatch; reset marks Default and clears the stored accent
  await page.locator("#settings-btn").click();
  await page.locator("#settings input[name=accent_custom]").evaluate((el: HTMLInputElement) => {
    el.value = "#c2410c";
    el.dispatchEvent(new Event("change", { bubbles: true }));
  });
  await expect(page.locator('#settings [data-swatch][aria-pressed="true"]')).toHaveCount(0);
  await expect(page.locator("#settings [data-custom-hex]")).toHaveText("#c2410c");
  await page.getByRole("button", { name: "Reset to default" }).click();
  await expect(page.locator("#settings [data-swatch]").first()).toHaveAttribute("aria-pressed", "true");
  expect(await page.evaluate(() => localStorage.getItem("netloom.accent"))).toBeNull();
});

test("the Projects header's New button text follows the accent's on-accent colour (Amber stays readable)", async ({ page }) => {
  await open(page, "sch");
  await page.locator("#settings-btn").click();
  await page.locator("#settings [data-swatch]", { hasText: "Amber" }).click();
  const btn = page.locator("#nav .nav-proj-head .nav-new");
  const onAccent = await page.evaluate(() => {
    const probe = document.createElement("span");
    probe.style.color = getComputedStyle(document.documentElement).getPropertyValue("--on-accent");
    document.body.appendChild(probe);
    const c = getComputedStyle(probe).color;
    probe.remove();
    return c;
  });
  // buttons transition `color` over 0.15s: wait for it to settle instead of reading mid-fade
  await expect.poll(() => btn.evaluate((el) => getComputedStyle(el).color)).toBe(onAccent);
  expect(onAccent).not.toBe("rgb(255, 255, 255)"); // white on amber is ~1.8:1
});

test("settings Appearance: chrome colours are per mode, refuse unreadable text and reset", async ({ page }) => {
  await open(page, "sch");
  await page.locator("#settings-btn").click();
  const ap = page.locator("#settings fieldset").first();
  const css = (v: string) => page.evaluate((n) => document.documentElement.style.getPropertyValue(n), v);
  const pick = (name: string, value: string, ev: "input" | "change") =>
    page.locator(`#settings input[name=${name}]`).evaluate((el: HTMLInputElement, a) => {
      el.value = a.value;
      el.dispatchEvent(new Event(a.ev, { bubbles: true }));
    }, { value, ev });
  await ap.getByRole("button", { name: "Light", exact: true }).click();
  expect(await css("--bg")).toBe("");
  await pick("chrome_bg", "#223344", "input");
  expect(await css("--bg")).toBe("#223344");
  await page.reload();
  expect(await css("--bg")).toBe("#223344");
  // the other mode has its own (default) colours; the first mode's value is kept
  await page.locator("#settings-btn").click();
  await ap.getByRole("button", { name: "Dark", exact: true }).click();
  expect(await css("--bg")).toBe("");
  await ap.getByRole("button", { name: "Light", exact: true }).click();
  expect(await css("--bg")).toBe("#223344");
  // an unreadable text colour is refused with a note; --t1 stays as it was
  await pick("chrome_bg", "#f4f3ee", "input");
  const t1 = await css("--t1");
  await pick("chrome_t1", "#f5f5f0", "change");
  await expect(page.locator("#chrome-note")).toContainText("contrast");
  expect(await css("--t1")).toBe(t1);
  // reset brings the theme colours back
  await page.getByRole("button", { name: "Reset colours" }).click();
  expect(await css("--bg")).toBe("");
  expect(await css("--t1")).toBe("");
  expect(await page.evaluate(() => localStorage.getItem("netloom.theme.custom"))).toBeNull();
  await expect(page.locator("#chrome-note")).not.toContainText("contrast");
});

test("settings Appearance: a KiCad theme file recolours the canvas; a non-theme is refused; reset undoes it", async ({ page }) => {
  await open(page, "sch");
  await page.locator("#settings-btn").click();
  const dir = new URL("./fixtures/kicad-theme/", import.meta.url).pathname;
  const small = JSON.parse(readFileSync(dir + "small.json", "utf8"));
  const stored = () => page.evaluate(() => localStorage.getItem("netloom.theme.canvas"));
  type Canvas = Record<string, { sch: Record<string, string>; pcb: Record<string, string> }>;
  const modes = async () => {
    const raw = await stored();
    return raw ? (JSON.parse(raw) as Canvas) : null;
  };
  await page.locator("#settings [data-import-file]").setInputFiles(dir + "small.json");
  await expect(page.locator("#settings [data-canvas-note]")).toContainText("small.json");
  const first = await modes();
  const mode = Object.keys(first ?? {})[0];
  expect(first?.[mode].sch.wire).toBe(small.schematic.wire);
  expect(first?.[mode].pcb["F.Cu"]).toBe(small.board.copper.f);
  await page.reload();
  expect(await modes()).toEqual(first);
  // a file that is no KiCad theme is refused and changes nothing
  await page.locator("#settings-btn").click();
  await page.locator("#settings [data-import-file]").setInputFiles(dir + "not-a-theme.json");
  await expect(page.locator("#settings [data-canvas-note]")).toHaveText("Not a KiCad colour theme");
  expect(await modes()).toEqual(first);
  await page.getByRole("button", { name: "Reset canvas colours" }).click();
  expect(await stored()).toBeNull();
});
