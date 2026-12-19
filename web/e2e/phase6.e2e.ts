// Editor and workspace features of phase 6: lasso, quick-place keys,
// auto-connect, cleanup, sections, comments, the measure tool and origins,
// part file import, version history, the git panel, crash recovery and
// sharing. Every test leaves the shared sample project as it found it.

import { at, click, expect, footprint, lasso, open, pcb, sch, symbol, test, until } from "./helpers";
import type { Page } from "@playwright/test";

const I2C = "zz_samples/i2c_sensor.kicad_sch";
const JUNK = "zz_samples/cleanup.kicad_sch";
const post = (page: Page, path: string, data: object) => page.request.post(path, { data });
const undo = (page: Page, file: string, kind: "sch" | "pcb" = "sch") => post(page, `/api/v1/${kind}/commands`, { file, commands: [{ op: "undo" }] });

test("Alt-drag lasso selects three of the sheet's parts by their centre", async ({ page }) => {
  await open(page, "sch");
  const doc = await sch(page);
  const centre = (ref: string): [number, number] => {
    const b = symbol(doc, ref).bbox;
    return [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2];
  };
  const pts = ["R1", "C1", "D1"].map(centre);
  const m = 2;
  const x0 = Math.min(...pts.map((p) => p[0])) - m;
  const x1 = Math.max(...pts.map((p) => p[0])) + m;
  const y0 = Math.min(...pts.map((p) => p[1])) - m;
  const y1 = Math.max(...pts.map((p) => p[1])) + m;
  const j1 = centre("J1");
  expect(j1[0] < x0 || j1[0] > x1 || j1[1] < y0 || j1[1] > y1).toBe(true); // J1 must stay outside the loop
  expect(doc.symbols.length).toBeGreaterThanOrEqual(5);
  await lasso(page, "sch", [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]);
  const panel = page.locator('[data-ws="sch"] .inspector');
  await expect(panel.locator("h2")).toHaveText(/\d+ items/);
  for (const ref of ["R1", "C1", "D1"]) await expect(panel).toContainText(ref);
  await expect(panel).not.toContainText("J1");
  expect(symbol(await sch(page), "R1").at).toEqual(symbol(doc, "R1").at); // a lasso only selects
  await page.keyboard.press("Escape");
});

test("a quick-place key starts placing its part at the cursor", async ({ page }) => {
  await open(page, "sch");
  const before = await sch(page);
  const spot: [number, number] = [before.bbox[0] + 5.08, before.bbox[1] + 5.08];
  const [x, y] = await at(page, "sch", spot);
  await page.mouse.move(x, y);
  await page.keyboard.press("r");
  await expect(page.locator("#st-hint")).toContainText("place Device:R");
  await page.mouse.click(x, y);
  const after = await until(() => sch(page), (d) => d.symbols.length === before.symbols.length + 1, "a resistor was placed");
  const placed = after.symbols.find((s: { uuid: string }) => !before.symbols.some((b: { uuid: string }) => b.uuid === s.uuid));
  expect(placed.lib_id).toBe("Device:R");
  expect(Math.hypot(placed.at[0] - spot[0], placed.at[1] - spot[1])).toBeLessThan(1.3); // on the grid point under the cursor
  await undo(page, "rc_led.kicad_sch");
});

test("auto-connect proposes the I2C and power pairs and writes the ticked ones as one undo step", async ({ page }) => {
  await open(page, "sch", I2C);
  const before = await sch(page, I2C);
  const [x, y] = await at(page, "sch", [before.bbox[0] + 1, before.bbox[1] + 1]);
  await page.mouse.click(x, y);
  await page.keyboard.press("ControlOrMeta+a");
  await page.locator('[data-ws="sch"] [data-act="connect"]').click();
  const panel = page.locator('[data-ws="sch"] .tick-panel');
  await expect(panel).toContainText("Auto-connect");
  await expect(panel.locator(".tp-row")).toHaveCount(4);
  await expect(panel).toContainText("U1.1 SDA — U2.1 SDA");
  await expect(panel).toContainText("power GND");
  // untick the clock: three pairs are written, SCL stays open
  await panel.locator(".tp-row", { hasText: "SCL" }).locator("input").uncheck();
  await expect(panel.locator("[data-apply]")).toHaveText("Connect 3");
  await panel.locator("[data-apply]").click();
  await expect(panel).toBeHidden();
  const pins = (d: { nets: { pins: string[][] }[] }) => d.nets.map((n) => n.pins.filter((p) => !p[0].startsWith("#")).map((p) => p.join(".")).sort().join(" ")).filter((s) => s.includes(" "));
  const after = await until(() => sch(page, I2C), (d) => pins(d).length === 3, "three nets join the two parts");
  expect(pins(after).sort()).toEqual(["U1.1 U2.1", "U1.3 U2.3", "U1.4 U2.4"]);
  await undo(page, I2C);
  expect(pins(await sch(page, I2C))).toEqual([]);
});

test("cleanup lists the junk by category and removes it as one undo step", async ({ page }) => {
  await open(page, "sch", JUNK);
  const before = await sch(page, JUNK);
  await page.locator('[data-ws="sch"] [data-act="cleanup"]').click();
  const panel = page.locator('[data-ws="sch"] .tick-panel');
  await expect(panel.locator(".tp-group h3")).toHaveText([/Dangling wires\s*2/i, /Labels used once\s*2/i, /Stray no-connects\s*5/i, /Unconnected power symbols\s*3/i]);
  await expect(panel.locator("[data-apply]")).toHaveText("Remove 12 and join wires");
  await panel.locator("[data-apply]").click();
  await expect(page.locator("#st-hint")).toContainText("12 removed, 2 wire runs joined");
  const after = await sch(page, JUNK);
  expect(after.no_connects.length).toBe(before.no_connects.length - 5);
  expect(after.labels.length).toBe(before.labels.length - 2);
  expect(after.symbols.length).toBe(before.symbols.length - 3);
  await undo(page, JUNK);
  const back = await sch(page, JUNK);
  expect([back.wires.length, back.labels.length, back.no_connects.length, back.symbols.length]).toEqual([before.wires.length, before.labels.length, before.no_connects.length, before.symbols.length]);
});

test("a named section groups the selected parts; a comment thread is pinned to them", async ({ page }) => {
  await open(page, "sch");
  const doc = await sch(page);
  const mid = (ref: string): [number, number] => {
    const b = symbol(doc, ref).bbox;
    return [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2];
  };
  await click(page, "sch", mid("R1"));
  await click(page, "sch", mid("D1"), { shift: true });
  await page.locator('[data-ws="sch"] [data-act="section"]').click();
  const form = page.locator('[data-ws="sch"] .tick-panel form');
  await form.locator("input[name=name]").fill("Output");
  await form.locator("select[name=title]").selectOption("bottom-right");
  await form.getByRole("button", { name: "Add section" }).click();
  const withSection = await until(() => sch(page), (d) => d.sections.length === 1, "the section exists");
  expect(withSection.sections[0].name).toBe("Output");
  expect(withSection.sections[0].members).toEqual(expect.arrayContaining(["R1", "D1"]));

  // comment on the same two parts
  await click(page, "sch", mid("R1"));
  await click(page, "sch", mid("D1"), { shift: true });
  await page.locator('[data-ws="sch"] [data-act="comments"]').click();
  const panel = page.locator('[data-ws="sch"] .comments');
  await expect(panel.locator("textarea[data-new]")).toHaveAttribute("placeholder", /2 selected items/);
  await panel.locator("textarea[data-new]").fill("Is 1k right for this LED?");
  await panel.getByRole("button", { name: "Comment", exact: true }).click();
  await expect(panel.locator(".cm-thread")).toHaveCount(1);
  await expect(panel.locator("textarea[data-new]")).toHaveValue("");
  await panel.locator(".cm-thread textarea").fill("Yes, about 1 mA.");
  await panel.locator(".cm-thread").getByRole("button", { name: "Reply" }).click();
  await expect(panel.locator(".cm-msg")).toHaveCount(2);
  await panel.getByRole("button", { name: "Resolve" }).click();
  const stored = (await until(() => sch(page), (d) => d.comments[0]?.resolved === true, "the thread is resolved")).comments[0];
  expect(stored.thread.map((m: { text: string }) => m.text)).toEqual(["Is 1k right for this LED?", "Yes, about 1 mA."]);
  expect(stored.anchors.length).toBe(2);
  await expect(panel).toContainText("0 open, 1 resolved");
  await panel.locator("[data-close]").click();
  for (let i = 0; i < 4; i++) await undo(page, "rc_led.kicad_sch"); // resolve, reply, comment, section
  const clean = await sch(page);
  expect([clean.sections.length, clean.comments.length]).toEqual([0, 0]);
});

test("the ruler measures the 2.54 mm pitch of the header and origins can be set", async ({ page }) => {
  await open(page, "pcb");
  const doc = await pcb(page);
  const [a, b] = footprint(doc, "J1").pads.map((p: { at: [number, number] }) => p.at);
  await page.locator('[data-ws="pcb"] [data-tool="measure"]').click();
  const from = await at(page, "pcb", [a[0] + 0.15, a[1] + 0.1]); // near the pads: the ruler snaps to them
  const to = await at(page, "pcb", [b[0] - 0.1, b[1] - 0.15]);
  await page.mouse.move(from[0], from[1]);
  await page.mouse.down();
  await page.mouse.move(to[0], to[1], { steps: 6 });
  await page.mouse.up();
  await expect(page.locator("#st-hint")).toContainText("measured 2.54 mm");
  await page.keyboard.press("Escape");

  // the drill / place origin is saved in the board; the grid origin is view only
  const corner: [number, number] = [doc.outline_bbox[0], doc.outline_bbox[1]];
  await page.locator('[data-ws="pcb"] [data-origin]').selectOption("aux");
  await click(page, "pcb", corner);
  const moved = await until(() => pcb(page), (d) => d.aux_origin[0] === corner[0] && d.aux_origin[1] === corner[1], "the drill origin is at the board corner");
  await page.locator('[data-ws="pcb"] [data-origin]').selectOption("grid");
  await click(page, "pcb", a);
  await expect(page.locator("#st-hint")).toContainText(`grid origin at ${a[0]}, ${a[1]} mm (view only)`);
  expect((await pcb(page)).rev).toBe(moved.rev); // nothing was written for the grid origin
  await page.locator('[data-ws="pcb"] [data-origin]').selectOption("grid-reset");
  await page.locator('[data-ws="pcb"] [data-origin]').selectOption("aux-reset");
  await until(() => pcb(page), (d) => d.aux_origin[0] === 0 && d.aux_origin[1] === 0, "the drill origin is back at 0, 0");
});

const SYMBOL = `(kicad_symbol_lib (version 20231120) (generator "e2e")
  (symbol "E2EPART" (in_bom yes) (on_board yes)
    (property "Reference" "U" (at 0 5 0) (effects (font (size 1.27 1.27))))
    (property "Value" "E2EPART" (at 0 -5 0) (effects (font (size 1.27 1.27))))
    (property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))
    (symbol "E2EPART_0_1" (rectangle (start -5 2.54) (end 5 -2.54) (stroke (width 0.25) (type default)) (fill (type background))))
    (symbol "E2EPART_1_1"
      (pin input line (at -7.62 0 0) (length 2.54) (name "IN" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))
      (pin output line (at 7.62 0 180) (length 2.54) (name "OUT" (effects (font (size 1.27 1.27)))) (number "2" (effects (font (size 1.27 1.27))))))))
`;

test("a part file is reviewed before it is added to the project library", async ({ page }) => {
  await open(page, "sch");
  await page.locator("#parts-btn").click();
  await page.locator("#parts [data-import-file]").setInputFiles({ name: "E2EPART.kicad_sym", mimeType: "text/plain", buffer: Buffer.from(SYMBOL) });
  const dlg = page.locator("#part-import");
  await expect(dlg).toBeVisible();
  await expect(dlg.locator(".pi-card")).toHaveCount(1);
  await expect(dlg.locator(".pi-card")).toContainText("E2EPART");
  await expect(dlg.locator(".pi-card")).toContainText("2 pins");
  await expect(dlg.locator(".pi-art svg")).toBeVisible();
  // nothing ticked: nothing can be added
  await dlg.locator(".pi-card input").uncheck();
  await expect(dlg.locator("[data-apply]")).toBeDisabled();
  await dlg.locator(".pi-card input").check();
  await dlg.locator("[data-apply]").click();
  await expect(dlg).toBeHidden();
  await expect(page.locator("#parts .pd-results")).toContainText("parts:E2EPART");
  // a second import of the same file asks before replacing
  await page.locator("#parts [data-import-file]").setInputFiles({ name: "E2EPART.kicad_sym", mimeType: "text/plain", buffer: Buffer.from(SYMBOL) });
  await expect(dlg.locator(".pi-card")).toContainText("already in the project library");
  await expect(dlg.locator(".pi-card input")).not.toBeChecked();
  await dlg.getByRole("button", { name: "Cancel" }).click();
  await page.locator("#parts [data-close]").click();
});

test("versions show who changed the file; preview is read-only; restore brings the content back", async ({ page }) => {
  await open(page, "sch");
  const before = await sch(page);
  await post(page, "/api/v1/sch/commands", { file: "rc_led.kicad_sch", actor: "you", commands: [{ op: "add-wire", points: [[20, 20], [30, 20]] }] });
  await post(page, "/api/v1/sch/commands", { file: "rc_led.kicad_sch", actor: "hermes", commands: [{ op: "add-wire", points: [[20, 25], [30, 25]] }] });
  await page.locator('#nav [data-nav="history"]').click();
  const pane = page.locator("#nav .nav-history");
  await expect(pane.locator(".hv-row").nth(0)).toContainText("AI");
  await expect(pane.locator(".hv-row").nth(0)).toContainText("current");
  await expect(pane.locator(".hv-row").nth(1).locator(".hv-who")).toHaveText("You");
  // preview the state before both wires
  const rows = await pane.locator(".hv-row").count();
  const target = pane.locator(".hv-row").nth(2);
  await target.getByRole("button", { name: "Preview" }).click();
  const bar = page.locator("#preview-bar");
  await expect(bar).toContainText("Read-only");
  await expect(bar).toContainText("restoring it would change");
  // an edit is refused while the old version is on screen
  await page.locator('[data-ws="sch"] [data-act="annotate"]').click();
  await expect(page.locator("#toast")).toContainText("read-only");
  page.once("dialog", (d) => void d.accept());
  await bar.getByRole("button", { name: "Restore this version" }).click();
  await expect(bar).toBeHidden();
  const restored = await until(() => sch(page), (d) => d.wires.length === before.wires.length, "the wires are gone again");
  expect(restored.symbols.length).toBe(before.symbols.length);
  await expect(pane.locator(".hv-row")).toHaveCount(Math.min(rows + 1, 50)); // the list keeps the newest 50
  await expect(pane.locator(".hv-row").first()).toContainText("restored version");
  await page.locator('#nav [data-nav="project"]').click();
});

test("git panel: commit ticked files with a message and draw that commit's changes", async ({ page }) => {
  await open(page, "sch");
  await page.locator('#nav [data-nav="history"]').click();
  const pane = page.locator("#nav .nav-history");
  const status = await (await page.request.get("/api/v1/git/status")).json();
  test.skip(!status.git, "git is not installed");
  if (!status.repo) await pane.getByRole("button", { name: "Initialise repository" }).click();
  const auto = pane.locator("input[name=auto]");
  await expect(auto).toBeVisible();
  if (await auto.isChecked()) await auto.uncheck();
  await expect(pane.locator("textarea[name=message]")).toBeVisible();
  // a repository made just now has no commit: give the file a first one, so the next commit has a before
  if (!(await (await page.request.get("/api/v1/git/log")).json()).commits.length) {
    await post(page, "/api/v1/git/stage", { paths: ["rc_led.kicad_sch"] });
    await post(page, "/api/v1/git/commit", { message: "Start the project" });
  }
  await post(page, "/api/v1/sch/commands", { file: "rc_led.kicad_sch", actor: "you", commands: [{ op: "add-wire", points: [[20, 30], [30, 30]] }] });
  await pane.locator("[data-git=refresh]").click();
  const file = (group: string) => pane.locator(`[data-group=${group}] .git-file`, { hasText: "rc_led.kicad_sch" }).first();
  await expect(file("unstaged")).toBeVisible();
  // an empty message: Commit says why and sends nothing
  await pane.locator("[data-git=commit]").click();
  await expect(pane.locator("[data-git-note]")).toBeVisible();
  await file("unstaged").getByRole("button", { name: "Stage" }).click();
  await expect(file("staged")).toBeVisible();
  await pane.locator("textarea[name=message]").fill("Add a test wire");
  await pane.locator("[data-git=commit]").click();
  await expect(page.locator("#toast")).toContainText("committed");
  // the graph: the new commit is on top, made by you, and HEAD is there
  const top = pane.locator(".hg-row[data-commit]").first();
  await expect(top).toContainText("Add a test wire");
  await expect(top.locator(".hv-who")).toHaveText("You");
  await expect(top.locator(".hg-ring")).toHaveCount(1);
  // search folds the other commits away, Clear filters brings them back
  const all = await pane.locator(".hg-row[data-commit]").count();
  await pane.locator("input[name=hq]").fill("test wire");
  await expect(pane.locator(".hg-row[data-commit]")).toHaveCount(1);
  await pane.locator("[data-hf=you]").click();
  await pane.locator("[data-hf=file]").click();
  await expect(pane.locator(".hg-row[data-commit]")).toHaveCount(1);
  await pane.locator("[data-hf=ai]").click();
  await pane.locator("[data-hf=you]").click();
  await expect(pane.locator(".hg-row[data-commit]")).toHaveCount(0);
  await pane.getByRole("button", { name: "Clear filters" }).click();
  await expect(pane.locator(".hg-row[data-commit]")).toHaveCount(all);
  await expect(pane.locator("input[name=hq]")).toHaveValue("");
  // the legend opens and closes; the branch picker offers every branch
  await pane.getByRole("button", { name: "Reading the graph" }).click();
  await expect(pane.locator("[data-legend]")).toContainText("where you are now");
  await pane.getByRole("button", { name: "Reading the graph" }).click();
  await expect(pane.locator("[data-legend]")).toHaveCount(0);
  await expect(pane.locator("select[name=hbranch] option").first()).toHaveText("All branches");
  await pane.locator("select[name=hbranch]").selectOption({ index: 1 });
  await expect(pane.locator(".hg-row[data-commit]")).toHaveCount(all);
  await pane.locator("select[name=hbranch]").selectOption("");
  // picking a commit lists its files with Diff, Restore and Branch from here
  await top.click();
  const detail = pane.locator(".hg-detail");
  await expect(detail.locator(".git-file")).toContainText(["rc_led.kicad_sch"]);
  await expect(detail.locator("[data-change]").first()).toContainText(/wire/);   // what changed, in words
  await expect(detail.getByRole("button", { name: "Restore" })).toBeEnabled();
  await expect(detail.getByRole("button", { name: "Branch from here" })).toBeEnabled();
  await detail.getByRole("button", { name: "Diff", exact: true }).click();
  const bar = page.locator("#preview-bar");
  await expect(bar).toContainText("Commit");
  await expect(bar).toContainText(/1 added/);
  await bar.getByRole("button", { name: "Back to the current file" }).click();
  await expect(bar).toBeHidden();
  await undo(page, "rc_led.kicad_sch");
  await auto.check(); // snapshots as before, for the tests that follow
  await page.locator('#nav [data-nav="project"]').click();
});

test("an autosaved draft is offered on start and can be restored or discarded", async ({ page }) => {
  const deck = "sim/rc_lowpass.cir";
  await page.addInitScript(() => localStorage.setItem("netloom.welcome.seen", "1"));
  await page.goto("/v6/?view=sch");
  const saved = (await (await page.request.get(`/api/v1/sim/deck?file=${encodeURIComponent(deck)}`)).json()).text as string;
  const draft = `${saved}* an unsaved line\n`;
  await post(page, "/api/v1/autosave", { kind: "sim", name: deck, file: deck, data: { text: draft }, summary: "1 more line" });
  await page.reload();
  const dlg = page.locator("#recovery");
  await expect(dlg).toBeVisible();
  await expect(dlg.locator(".rc-row")).toContainText(deck);
  await expect(dlg.locator(".rc-row")).toContainText("newer than the saved file");
  await dlg.getByRole("button", { name: "Restore" }).click();
  await expect(dlg).toBeHidden();
  await expect(page.locator("#views [data-view=sim]")).toHaveClass(/sel/);
  await expect(page.locator(".deck-text")).toHaveValue(draft);
  expect((await (await page.request.get(`/api/v1/sim/deck?file=${encodeURIComponent(deck)}`)).json()).text).toBe(saved); // the file itself is untouched
  // Discard removes the draft for good
  await page.reload();
  await expect(dlg).toBeVisible();
  await dlg.getByRole("button", { name: "Discard" }).click();
  await expect(dlg).toBeHidden();
  expect((await (await page.request.get("/api/v1/autosave")).json()).drafts).toEqual([]);
  await page.reload();
  await expect(page.locator("#live")).toContainText("live");
  await expect(dlg).toBeHidden();
});

test("sharing shows a PIN per role and a guest is held to its role", async ({ page, playwright }) => {
  await open(page, "sch");
  const state = await (await page.request.get("/api/v1/share")).json();
  test.skip(!state.lan, "no local network address in this environment");
  await page.locator("#share-btn").click();
  const dlg = page.locator("#share");
  await expect(dlg).toContainText("not encrypted");
  await dlg.locator("select[name=role]").selectOption("comment");
  await dlg.getByRole("button", { name: "Start sharing" }).click();
  await expect(dlg.locator(".sh-pin")).toHaveText(/^\d{3} \d{3}$/);
  await expect(dlg.locator(".sh-role")).toHaveText("can comment");
  await expect(page.locator("#share-btn")).toHaveClass(/on/);
  const live = await (await page.request.get("/api/v1/share")).json();
  const guest = await playwright.request.newContext({ baseURL: live.url });
  try {
    expect((await guest.get("/api/v1/project")).status()).toBe(401);
    expect((await guest.post("/share/join", { data: { pin: "000000" } })).status()).toBe(403);
    const joined = await guest.post("/share/join", { data: { pin: live.access[0].pin, name: "Ada" } });
    expect(await joined.json()).toMatchObject({ ok: true, name: "Ada", role: "comment" });
    expect((await guest.get("/api/v1/sch?file=rc_led.kicad_sch")).status()).toBe(200);
    for (const path of ["/api/v1/settings", "/api/v1/projects", "/api/v1/git/status", "/api/v1/share"]) expect((await guest.get(path)).status()).toBe(403);
    const edit = await guest.post("/api/v1/sch/commands", { data: { file: "rc_led.kicad_sch", commands: [{ op: "add-wire", points: [[1, 1], [2, 1]] }] } });
    expect(edit.status()).toBe(403);
    await dlg.getByRole("button", { name: "Refresh" }).click();
    await expect(dlg.locator(".sh-guest")).toContainText("Ada");
    await dlg.getByRole("button", { name: "Stop sharing" }).click();
    await expect(dlg.getByRole("button", { name: "Start sharing" })).toBeVisible();
    await expect(page.locator("#share-btn")).not.toHaveClass(/on/);
  } finally {
    await guest.dispose();
    await post(page, "/api/v1/share/stop", {});
  }
});
