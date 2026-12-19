// Fixes from the usability pass: cut and paste moves the items instead of losing them,
// a drawn wire is one undo step, and starting a placement twice keeps the ghost.

import { mkdirSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { at, click, expect, mod, open, sch, symbol, test, until } from "./helpers";

type Sym = { uuid: string; ref: string; at: [number, number]; bbox: number[] };
/** Zoom out so there is free sheet around the drawing. */
async function zoomOut(page: import("@playwright/test").Page): Promise<void> {
  const canvas = (await page.locator('[data-ws="sch"] canvas').boundingBox())!;
  await page.mouse.move(canvas.x + canvas.width / 2, canvas.y + canvas.height / 2);
  await page.mouse.wheel(0, 700);
}

const mid = (s: Sym): [number, number] => [(s.bbox[0] + s.bbox[2]) / 2, (s.bbox[1] + s.bbox[3]) / 2];

test("schematic: cut then paste moves the part in one undo step and loses nothing", async ({ page }) => {
  await open(page, "sch");
  const doc = await sch(page);
  const r1: Sym = symbol(doc, "R1");
  await zoomOut(page);
  await click(page, "sch", mid(r1));
  await page.locator("body").press(`${mod}+x`);
  await expect(page.locator("#st-hint")).toContainText("cut 1 item");
  expect(symbol(await sch(page), "R1"), "a cut alone removes nothing").toBeTruthy();
  const to = await at(page, "sch", [mid(r1)[0] + 20.32, mid(r1)[1] + 10.16]);
  await page.mouse.move(to[0], to[1]);
  await page.locator("body").press(`${mod}+v`);
  const moved = await until(() => sch(page), (d) => symbol(d, "R1").at[0] !== r1.at[0], "R1 moved by the paste");
  expect(moved.symbols.length).toBe(doc.symbols.length);
  expect(symbol(moved, "R1").uuid).toBe(r1.uuid);
  await page.locator("body").press(`${mod}+z`);
  await until(() => sch(page), (d) => symbol(d, "R1").at[0] === r1.at[0] && symbol(d, "R1").at[1] === r1.at[1], "one undo puts R1 back");
});

test("schematic: a wire drawn around a corner is one undo step", async ({ page }) => {
  await open(page, "sch");
  const doc = await sch(page);
  await zoomOut(page);
  const xs = doc.symbols.flatMap((s: Sym) => [s.bbox[0], s.bbox[2]]);
  const ys = doc.symbols.flatMap((s: Sym) => [s.bbox[1], s.bbox[3]]);
  const a: [number, number] = [Math.max(...xs) + 10.16, Math.min(...ys)];
  const b: [number, number] = [a[0] + 10.16, a[1] + 10.16];
  await page.locator("body").press("w");
  await click(page, "sch", a);
  await click(page, "sch", b);
  await page.locator("body").press("Enter");
  await page.locator("body").press("Escape");
  await until(() => sch(page), (d) => d.wires.length === doc.wires.length + 2, "two legs drawn");
  await page.locator("body").press(`${mod}+z`);
  await until(() => sch(page), (d) => d.wires.length === doc.wires.length, "one undo removes both legs");
});

test("schematic: pressing P twice keeps the ghost, and a click still places the symbol", async ({ page }) => {
  await open(page, "sch");
  const doc = await sch(page);
  await zoomOut(page);
  const xs = doc.symbols.flatMap((s: Sym) => [s.bbox[0], s.bbox[2]]);
  const ys = doc.symbols.flatMap((s: Sym) => [s.bbox[1], s.bbox[3]]);
  const spot: [number, number] = [Math.max(...xs) + 15.24, Math.max(...ys) + 5.08];
  const p = await at(page, "sch", spot);
  await page.mouse.move(p[0], p[1]);
  await page.locator("body").press("p");
  await page.waitForTimeout(600);
  await page.locator("body").press("p");
  await page.waitForTimeout(600);
  await page.mouse.click(p[0], p[1]);
  await until(() => sch(page), (d) => d.symbols.length === doc.symbols.length + 1, "the second P still places a GND");
});

test("Esc in a properties field leaves the part as it was", async ({ page }) => {
  await open(page, "sch");
  const panel = page.locator('[data-ws="sch"] .inspector');
  await panel.locator(".link", { hasText: "C1" }).click();
  const ref = panel.locator('[data-edit="reference"]');
  await ref.fill("C77");
  await ref.press("Escape");
  await page.waitForTimeout(600);
  expect(symbol(await sch(page), "C77"), "nothing was renamed").toBeFalsy();
  await expect(page.locator("#toast")).not.toContainText("C77");
});

test("renaming another file keeps the open schematic open", async ({ page }) => {
  const root: string = (await (await page.request.get("/api/v1/project")).json()).path;
  mkdirSync(join(root, "sim"), { recursive: true });
  writeFileSync(join(root, "sim", "keep_deck.cir"), "* deck\n.end\n");
  try {
    await open(page, "sch", "zz_samples/cleanup.kicad_sch");
    const nav = page.locator("#nav");
    await nav.locator(".nav-refresh").click();
    const deck = nav.locator(".nav-frow", { hasText: "keep_deck.cir" });
    page.once("dialog", (d) => void d.accept("kept_deck"));
    await deck.locator('[data-file-op="rename"]').click();
    await expect(nav.locator(".nav-frow", { hasText: "kept_deck.cir" })).toBeVisible();
    expect(new URL(page.url()).searchParams.get("file")).toBe("zz_samples/cleanup.kicad_sch");
    await expect(page.locator('[data-ws="sch"] .inspector')).toContainText("cleanup.kicad_sch");
  } finally {
    for (const n of ["keep_deck.cir", "kept_deck.cir"]) rmSync(join(root, "sim", n), { force: true });
  }
});

test("chat: an action on another thread does not switch to it, and Shift+Enter keeps the line break", async ({ page }) => {
  await open(page, "sch");
  await page.locator("#chat-btn").click();
  const panel = page.locator("#chat");
  const channel = () => page.evaluate(() => localStorage.getItem("netloom.chat.channel") ?? "");
  // a second thread with one message that has two lines
  await page.locator("body").press(`${mod}+Shift+o`);
  const box = panel.locator(".ch-text");
  await box.click();
  await page.keyboard.type("first line");
  await page.keyboard.press("Shift+Enter");
  await page.keyboard.type("second line");
  await page.keyboard.press("Enter");
  const sent = panel.locator(".ch-msg.me").last();
  await expect(sent).toContainText("first line");
  expect((await sent.innerText()).replace(/\s+/g, " ")).toContain("first line second line");
  const other = await channel();
  // back in the main thread, rename the other one from the list: still in main
  await panel.locator(".ch-channel").click();
  await panel.locator('.ch-titem[data-thread="main"]').click();
  await expect(panel.locator(".ch-tpop")).toBeHidden();
  expect(await channel()).toBe("main");
  await panel.locator(".ch-channel").click();
  await panel.locator(`.ch-titem[data-thread="${other}"] [data-act="rename"]`).click();
  await panel.locator(".ch-trename").press("Escape");
  expect(await channel()).toBe("main");
  await panel.locator(".ch-channel").press("Escape");
});

test("assembly: Esc in New assembly creates nothing, also after an earlier Create", async ({ page }) => {
  const root: string = (await (await page.request.get("/api/v1/project")).json()).path;
  const made = () => readdirSync(root).filter((n) => n.endsWith(".assembly.json"));
  const before = made();
  try {
    await open(page, "sch");
    await page.locator('#views [data-view="asm"]').click();
    const bar = page.getByRole("button", { name: "New assembly", exact: true });
    await bar.click();
    await page.locator("dialog.asm-dialog input[name=name]").fill("esc_one");
    await page.locator("dialog.asm-dialog button[value=ok]").click();
    await expect.poll(() => made().length).toBe(before.length + 1);
    await bar.click();
    await expect(page.locator("dialog.asm-dialog")).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.locator("dialog.asm-dialog")).toBeHidden();
    await page.waitForTimeout(800);
    expect(made().length).toBe(before.length + 1);
  } finally {
    for (const n of made()) if (!before.includes(n)) rmSync(join(root, n), { force: true });
  }
});

test("simulation: Cmd+X in a text field cuts text, not the selected part", async ({ page }) => {
  await open(page, "sim");
  const ws = '[data-ws="sim"]';
  if (await page.locator(`${ws} .sim-example`).isVisible()) await page.locator(`${ws} .sim-example`).click();
  await expect(page.locator(`${ws} .sim-file`)).toHaveValue(/\.kicad_sch$/);
  const file = await page.locator(`${ws} .sim-file`).inputValue();
  await page.locator(`${ws} .sim-insp .link`, { hasText: "V1" }).click();
  await expect(page.locator(`${ws} .sim-insp h2`)).toHaveText("V1");
  const before = (await sch(page, file)).symbols.length;
  const field = page.locator(`${ws} .sim-insp input`).first();
  await field.click();
  await page.keyboard.press(`${mod}+a`);
  await page.keyboard.press(`${mod}+x`);
  await page.waitForTimeout(700);
  expect((await sch(page, file)).symbols.length).toBe(before);
  await page.keyboard.press("Escape");
});

test("assembly: a file that does not load says so instead of offering a new assembly", async ({ page }) => {
  let fail = true;
  await page.route("**/api/v1/assembly", (r) => r.fulfill({ json: { ok: true, files: ["rig.assembly.json"], boards: ["rc_led.kicad_pcb"] } }));
  await page.route("**/api/v1/assembly/file?*", (r) =>
    fail ? r.fulfill({ status: 422, json: { ok: false, reason: "rig.assembly.json is not valid JSON" } }) : r.continue());
  await open(page, "sch");
  await page.locator('#views [data-view="asm"]').click();
  const card = page.locator('[data-ws="asm"] .asm-empty-card');
  await expect(card.locator("h2")).toHaveText("This assembly can't be opened");
  await expect(card).toContainText("rig.assembly.json");
  await expect(card.getByRole("button", { name: "Create assembly" })).toHaveCount(0);
  await expect(card.getByRole("button", { name: "Try again" })).toBeVisible();
  fail = false;
});

test("Space still pans after a top-bar button was clicked with the mouse", async ({ page }) => {
  await open(page, "sch");
  const theme = page.locator("#theme");
  const before = await theme.getAttribute("title");
  await theme.click(); // the button keeps the focus, as after any mouse click
  const mode = await theme.getAttribute("title");
  expect(mode).not.toBe(before);
  const p0 = await at(page, "sch", [100, 100]);
  const box = (await page.locator('[data-ws="sch"] canvas').first().boundingBox())!;
  const x = box.x + box.width / 2;
  const y = box.y + box.height / 2;
  await page.mouse.move(x, y);
  await page.keyboard.down("Space");
  await page.mouse.down();
  await page.mouse.move(x + 120, y + 40, { steps: 4 });
  await page.mouse.up();
  await page.keyboard.up("Space");
  const p1 = await at(page, "sch", [100, 100]);
  expect(Math.round(p1[0] - p0[0])).toBe(120); // the view moved with the drag
  expect(Math.round(p1[1] - p0[1])).toBe(40);
  expect(await theme.getAttribute("title")).toBe(mode); // and the button did not fire again
});

test("schematic: a cut pasted into another sheet moves the part there", async ({ page }) => {
  const other = "zz_samples/cleanup.kicad_sch";
  const undo = (file: string) => page.request.post("/api/v1/sch/commands", { data: { file, commands: [{ op: "undo" }] } });
  await open(page, "sch");
  const src = await sch(page);
  const dst = await sch(page, other);
  const r1: Sym = symbol(src, "R1");
  await zoomOut(page);
  await click(page, "sch", mid(r1));
  await page.locator("body").press(`${mod}+x`);
  await expect(page.locator("#st-hint")).toContainText("cut 1 item");
  await page.locator("#file").selectOption(other);
  await until(() => page.evaluate(() => new URL(location.href).searchParams.get("file")), (f) => f === other, "the other sheet is open");
  const canvas = (await page.locator('[data-ws="sch"] canvas').boundingBox())!;
  await page.mouse.move(canvas.x + canvas.width / 2, canvas.y + canvas.height / 2);
  let pasted = false;
  try {
    await page.locator("body").press(`${mod}+v`);
    await until(() => sch(page, other), (d) => d.symbols.length === dst.symbols.length + 1, "the part arrived in the other sheet");
    pasted = true;
    await until(() => sch(page), (d) => d.symbols.length === src.symbols.length - 1 && !d.symbols.some((s: Sym) => s.uuid === r1.uuid), "the original left its sheet");
    await expect(page.locator("#st-hint")).toContainText("moved 1 item here from rc_led.kicad_sch");
  } finally {
    if (pasted) await undo(other);
    if ((await sch(page)).symbols.length < src.symbols.length) await undo("rc_led.kicad_sch");
  }
  expect((await sch(page)).symbols.some((s: Sym) => s.uuid === r1.uuid), "one undo per file takes the move back").toBe(true);
  expect((await sch(page, other)).symbols.length).toBe(dst.symbols.length);
});
