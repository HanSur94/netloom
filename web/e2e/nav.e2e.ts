// Project pane: the project's files open in their workspaces, the pane
// folds away (remembered), and another project can be opened.

import { existsSync, mkdirSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { expect, open, test } from "./helpers";

test("files open in their workspace; the pane folds away", async ({ page }) => {
  await open(page, "sch");
  const nav = page.locator("#nav");
  await expect(nav).toBeVisible();
  // the selected file: the open project's own row is selected too once a test before this one switched projects
  await expect(nav.locator(".nav-item.sel[data-file]")).toContainText("rc_led.kicad_sch");
  await nav.locator('[data-file="rc_led.kicad_pcb"]').click();
  await expect(page.locator('#views [data-view="pcb"]')).toHaveClass(/sel/);
  await expect(nav.locator(".nav-item.sel[data-file]")).toContainText("rc_led.kicad_pcb");
  await expect(page.locator("#file")).toHaveValue("rc_led.kicad_pcb");
  await nav.locator('[data-file="sim/rc_lowpass.cir"]').click();
  await expect(page.locator('#views [data-view="sim"]')).toHaveClass(/sel/);
  await expect(page.locator('[data-ws="sim"] .sim-deck')).toBeVisible();
  // fold away, remembered across reloads; the canvas gets the width
  const stage = page.locator("#stage");
  const w0 = (await stage.boundingBox())!.width;
  await page.locator("#nav-btn").click();
  await expect(nav).toBeHidden();
  expect((await stage.boundingBox())!.width).toBeGreaterThan(w0 + 150);
  await page.reload();
  await expect(page.locator("#nav")).toBeHidden();
  await page.locator("#nav-btn").click();
  await expect(page.locator("#nav")).toBeVisible();
});

test("another project opens from the pane, and the viewer follows", async ({ page }) => {
  await open(page, "sch");
  const home: string = (await (await page.request.get("/api/v1/project")).json()).path;
  const nav = page.locator("#nav");
  const other = nav.locator(".nav-project", { hasText: "other_board" });
  await expect(other).toBeVisible();
  await nav.locator(".nav-filter").fill("other");
  await expect(nav.locator(".nav-project")).toHaveCount(1);
  try {
    await other.click();
    await expect(page).toHaveTitle(/other_board/);
    await expect(nav.locator(".nav-head b")).toHaveText("other_board");
    await expect(nav.locator('[data-file="other.kicad_pcb"]')).toBeVisible();
    // projects outside the scan are refused
    const bad = await page.request.post("/api/v1/project/open", { data: { path: "/etc" } });
    expect(bad.status()).toBe(404);
  } finally {
    await page.request.post("/api/v1/project/open", { data: { path: home } });
  }
  await page.reload();
  await expect(page.locator("#nav .nav-head b")).not.toHaveText("other_board");
});

test("the Projects header's New button opens the new-project flow, by mouse and keyboard", async ({ page }) => {
  await page.goto("/v6/?view=sch");
  await page.evaluate(() => localStorage.setItem("netloom.welcome.seen", "1"));
  const btn = page.locator("#nav .nav-proj-head .nav-new");
  const target = page.locator("#welcome .welcome-target input[value=new]");
  await page.goto("/v6/?view=sch");
  await expect(btn).toHaveAccessibleName("Create a new project");
  await expect(btn).toHaveAttribute("title", "Create a new project");
  await btn.click();
  await expect(target).toBeChecked();
  for (const key of ["Enter", "Space"]) {
    await page.goto("/v6/?view=sch");
    await expect(page.locator("#welcome")).toBeHidden();
    await btn.focus();
    await page.keyboard.press(key);
    await expect(target).toBeChecked();
  }
});

test("the New button is disabled with the server's reason while a board run is running", async ({ page }) => {
  await page.goto("/v6/?view=sch");
  await page.evaluate(() => localStorage.setItem("netloom.welcome.seen", "1"));
  await page.goto("/v6/?view=sch");
  const btn = page.locator("#nav .nav-proj-head .nav-new");
  await expect(btn).toHaveAttribute("aria-disabled", "false");
  const dir: string = (await (await page.request.get("/api/v1/project")).json()).path;
  const run = `${dir}/.netloom/workflow/run.json`;
  const fs = await import("node:fs");
  const before = fs.existsSync(run) ? fs.readFileSync(run) : null;
  fs.mkdirSync(`${dir}/.netloom/workflow`, { recursive: true });
  fs.writeFileSync(run, JSON.stringify({ status: "running" }));
  try {
    await page.locator("#nav .nav-refresh").click();
    await expect(btn).toHaveAttribute("aria-disabled", "true");
    await expect(btn).toHaveAttribute("title", /a board run is running in .*wait for it to finish/);
    await expect(btn).toHaveAttribute("aria-description", /a board run is running/);
    await btn.click({ force: true });
    await expect(page.locator("#welcome")).toBeHidden();
  } finally {
    if (before) fs.writeFileSync(run, before);
    else fs.rmSync(run, { force: true });
  }
  await page.locator("#nav .nav-refresh").click();
  await expect(btn).toHaveAttribute("aria-disabled", "false");
});

test("the Projects header keeps label, New and rescan on one line", async ({ page }) => {
  await page.goto("/v6/?view=sch");
  const head = page.locator("#nav .nav-proj-head");
  const box = (await head.boundingBox())!;
  const lab = (await head.locator("> span").first().boundingBox())!;
  const n = (await head.locator(".nav-new").boundingBox())!;
  const r = (await head.locator(".nav-refresh").boundingBox())!;
  expect(Math.max(lab.y, n.y, r.y) - Math.min(lab.y, n.y, r.y)).toBeLessThan(box.height);
  expect(r.x + r.width).toBeLessThanOrEqual(box.x + box.width + 1);
  expect(lab.x + lab.width).toBeLessThanOrEqual(n.x + 1);
});

test("a project is deleted from the pane after a confirmation, into the trash folder", async ({ page }) => {
  await open(page, "sch");
  const nav = page.locator("#nav");
  const other = await nav.locator(".nav-project", { hasText: "other_board" }).getAttribute("data-project");
  const root = dirname(other!);
  const doomed = join(root, "doomed_board");
  mkdirSync(doomed, { recursive: true });
  writeFileSync(join(doomed, "doomed_board.kicad_sch"), "");
  await nav.locator(".nav-refresh").click();
  const row = nav.locator(".nav-prow", { hasText: "doomed_board" });
  await expect(row).toBeVisible();
  // declined: nothing happens
  let asked = "";
  page.once("dialog", (d) => { asked = d.message(); void d.dismiss(); });
  await row.locator(".nav-del").click();
  expect(asked).toContain('Delete the project "doomed_board"?');
  expect(existsSync(doomed)).toBe(true);
  // the name has to match on the server too
  const wrong = await page.request.post("/api/v1/project/delete", { data: { path: doomed, name: "other" } });
  expect(wrong.status()).toBe(400);
  // confirmed: gone from the list, the folder with its file is in the trash
  page.once("dialog", (d) => void d.accept());
  await row.locator(".nav-del").click();
  await expect(nav.locator(".nav-project", { hasText: "doomed_board" })).toHaveCount(0);
  expect(existsSync(doomed)).toBe(false);
  const kept = readdirSync(join(root, ".netloom-trash")).filter((n) => n.startsWith("doomed_board-"));
  expect(kept.length).toBe(1);
  expect(existsSync(join(root, ".netloom-trash", kept[0], "doomed_board.kicad_sch"))).toBe(true);
  // the open project and the other one are still there
  await expect(nav.locator(".nav-project", { hasText: "other_board" })).toBeVisible();
});

test("a simulation and an assembly are renamed and deleted from the pane", async ({ page }) => {
  await open(page, "sch");
  const root: string = (await (await page.request.get("/api/v1/project")).json()).path;
  mkdirSync(join(root, "sim"), { recursive: true });
  writeFileSync(join(root, "sim", "ops_deck.cir"), "* deck\n.end\n");
  writeFileSync(join(root, "ops_stack.assembly.json"), JSON.stringify({ schema: 1, name: "ops_stack", boards: [], cables: [] }));
  const nav = page.locator("#nav");
  try {
    await nav.locator(".nav-refresh").click();
    const deck = nav.locator(".nav-frow", { hasText: "ops_deck.cir" });
    await expect(deck).toBeVisible();
    await expect(nav.locator(".nav-sec", { hasText: "Assemblies" })).toBeVisible();
    // rename: the prompt offers the name without extension
    let offered = "";
    page.once("dialog", (d) => { offered = d.defaultValue(); void d.accept("ops_filter"); });
    await deck.locator('[data-file-op="rename"]').click();
    await expect(nav.locator(".nav-frow", { hasText: "ops_filter.cir" })).toBeVisible();
    expect(offered).toBe("ops_deck");
    expect(existsSync(join(root, "sim", "ops_filter.cir"))).toBe(true);
    expect(existsSync(join(root, "sim", "ops_deck.cir"))).toBe(false);
    // a refused name says why and changes nothing
    const bad = await page.request.post("/api/v1/files/rename", { data: { file: "sim/ops_filter.cir", name: "../x" } });
    expect(bad.status()).toBe(400);
    // delete: declined keeps it, confirmed moves it to the project's trash
    const stack = nav.locator(".nav-frow", { hasText: "ops_stack.assembly.json" });
    page.once("dialog", (d) => void d.dismiss());
    await stack.locator('[data-file-op="delete"]').click();
    expect(existsSync(join(root, "ops_stack.assembly.json"))).toBe(true);
    page.once("dialog", (d) => void d.accept());
    await stack.locator('[data-file-op="delete"]').click();
    await expect(nav.locator(".nav-frow", { hasText: "ops_stack.assembly.json" })).toHaveCount(0);
    expect(existsSync(join(root, "ops_stack.assembly.json"))).toBe(false);
    const trash = join(root, ".netloom", "trash");
    expect(readdirSync(trash).some((t) => existsSync(join(trash, t, "ops_stack.assembly.json")))).toBe(true);
    // the app still shows the project
    await expect(nav.locator('[data-file="rc_led.kicad_sch"]')).toBeVisible();
  } finally {
    for (const f of [join("sim", "ops_deck.cir"), join("sim", "ops_filter.cir"), "ops_stack.assembly.json"]) rmSync(join(root, f), { force: true });
    rmSync(join(root, ".netloom", "trash"), { recursive: true, force: true });
  }
});

test("the Design tab without a document shows an empty state with two actions", async ({ page }) => {
  await page.goto("/v6/?view=sch");
  await page.evaluate(() => localStorage.setItem("netloom.welcome.seen", "1"));
  await page.goto("/v6/?view=sch");
  await page.locator('#nav [data-nav="design"]').click();
  await page.locator("body").press("3");
  const pane = page.locator("#nav .nav-design");
  await expect(pane.locator(".nav-empty-title")).toHaveText("Nothing open yet");
  await expect(pane).toContainText("Parts and nets of the open schematic or board appear here.");
  await expect(pane).not.toContainText("to list its parts and nets");
  await expect(pane.locator('.nav-empty-ic[aria-hidden="true"]')).toHaveCount(1);
  await expect(pane.locator("button")).toHaveText(["Open a file", "New project"]);
  for (const theme of ["dark", "light"]) {
    await page.evaluate((t) => (t === "light" ? document.documentElement.setAttribute("data-theme", "light") : document.documentElement.removeAttribute("data-theme")), theme);
    const p = (await pane.boundingBox())!;
    const g = (await pane.locator(".nav-design-empty").boundingBox())!;
    expect(Math.abs(g.x + g.width / 2 - (p.x + p.width / 2))).toBeLessThan(4);
    const color = await pane.locator(".nav-empty-title").evaluate((e) => getComputedStyle(e).color);
    const ground = await pane.locator(".nav-empty-ic").evaluate((e) => getComputedStyle(e).backgroundColor);
    expect(color).not.toBe(ground);
  }
  await page.evaluate(() => document.documentElement.removeAttribute("data-theme"));
  // keyboard: Tab from the Design tab button, visible focus
  await page.locator('#nav [data-nav="design"]').focus();
  for (const name of ["Open a file", "New project"]) {
    await page.keyboard.press("Tab");
    const b = pane.getByRole("button", { name });
    await expect(b).toBeFocused();
    const o = await b.evaluate((e) => ({ s: getComputedStyle(e).outlineStyle, w: parseFloat(getComputedStyle(e).outlineWidth) }));
    expect(o.s).not.toBe("none");
    expect(o.w).toBeGreaterThan(0);
  }
});

test("Open a file goes to the Project tab, by mouse and keyboard", async ({ page }) => {
  await page.goto("/v6/?view=sch");
  await page.evaluate(() => localStorage.setItem("netloom.welcome.seen", "1"));
  await page.goto("/v6/?view=sch");
  for (const how of ["click", "Enter", "Space"]) {
    await page.locator('#nav [data-nav="design"]').click();
    await page.locator("body").press("3");
    const b = page.locator("#nav .nav-empty-open");
    if (how === "click") await b.click();
    else {
      await b.focus();
      await page.keyboard.press(how);
    }
    await expect(page.locator('#nav [data-nav="project"]')).toHaveAttribute("aria-pressed", "true");
    await expect(page.locator("#nav .nav-files")).toBeVisible();
    await expect(page.locator("#nav .nav-design")).toBeHidden();
  }
});

test("New project on the Design tab opens the new-project flow, and is blocked while the server is busy", async ({ page }) => {
  await page.goto("/v6/?view=sch");
  await page.evaluate(() => localStorage.setItem("netloom.welcome.seen", "1"));
  await page.goto("/v6/?view=sch");
  const target = page.locator("#welcome .welcome-target input[value=new]");
  const open = async () => {
    await page.locator('#nav [data-nav="design"]').click();
    await page.locator("body").press("3");
    return page.locator("#nav .nav-empty-new");
  };
  await (await open()).click();
  await expect(target).toBeChecked();
  for (const key of ["Enter", "Space"]) {
    await page.goto("/v6/?view=sch");
    await expect(page.locator("#welcome")).toBeHidden();
    await (await open()).focus();
    await page.keyboard.press(key);
    await expect(target).toBeChecked();
  }
  // busy: mirrors "+ New"
  await page.goto("/v6/?view=sch");
  const dir: string = (await (await page.request.get("/api/v1/project")).json()).path;
  const run = `${dir}/.netloom/workflow/run.json`;
  const fs = await import("node:fs");
  const before = fs.existsSync(run) ? fs.readFileSync(run) : null;
  fs.mkdirSync(`${dir}/.netloom/workflow`, { recursive: true });
  fs.writeFileSync(run, JSON.stringify({ status: "running" }));
  try {
    await page.locator('#nav [data-nav="project"]').click();
    await page.locator("#nav .nav-refresh").click();
    await expect(page.locator("#nav .nav-new")).toHaveAttribute("aria-disabled", "true");
    const nb = await open();
    await expect(nb).toHaveAttribute("aria-disabled", "true");
    await expect(nb).toHaveAttribute("title", /a board run is running/);
    await nb.click({ force: true });
    await expect(page.locator("#welcome")).toBeHidden();
  } finally {
    if (before) fs.writeFileSync(run, before);
    else fs.rmSync(run, { force: true });
  }
});
