// Files tab: six counted groups, the project tree with filter, keyboard
// navigation, opening files in their views, hidden files and live refresh.

import * as fs from "node:fs";
import { expect, open, test } from "./helpers";

async function filesTab(page: import("@playwright/test").Page) {
  await open(page, "sch");
  await page.locator('#nav [data-nav="files"]').click();
  const pane = page.locator('#nav [data-pane="files"]');
  await expect(pane).toBeVisible();
  await expect(pane.locator(".files-row").first()).toBeVisible();
  return pane;
}

test("the tabs are Project, Design, Files, History and the choice survives a reload", async ({ page }) => {
  await filesTab(page);
  await expect(page.locator("#nav .nav-tabs button")).toHaveText(["Project", "Design", "Files", "History"]);
  await page.reload();
  await expect(page.locator('#nav [data-pane="files"]')).toBeVisible();
  expect(await page.evaluate(() => localStorage.getItem("netloom.nav.tab"))).toBe("files");
});

test("six groups with counts fold by click, in memory only", async ({ page }) => {
  // diagrams that earlier tests saved from the chat are not part of this test's project
  const root: string = (await (await page.request.get("/api/v1/project")).json()).path;
  const diagrams = `${root}/docs/diagrams`;
  for (const n of fs.readdirSync(diagrams)) if (n !== "overview.mmd") fs.rmSync(`${diagrams}/${n}`, { force: true });
  const pane = await filesTab(page);
  const heads = pane.locator(".files-group");
  await expect(heads).toHaveCount(6);
  await expect(heads.nth(0)).toContainText("Design");
  // KiCad's local settings (.kicad_prl, not in git) count as design files where they exist
  const tree = await (await page.request.get("/api/v1/files")).json();
  const local = (tree.children as { path: string }[]).filter((c) => c.path.endsWith(".kicad_prl")).length;
  await expect(heads.nth(0).locator(".sub")).toHaveText(String(8 + local));
  await expect(heads.nth(1).locator(".sub")).toHaveText("1");
  await expect(heads.nth(2)).toContainText("Docs");
  await expect(heads.nth(2).locator(".sub")).toHaveText("1");   // only docs/diagrams/overview.mmd; the render counts under Outputs
  await expect(heads.nth(4)).toContainText("Libraries");
  await expect(heads.nth(4).locator(".sub")).toHaveText("2");
  await expect(heads.nth(5).locator(".sub")).toHaveText("0");
  await expect(pane.locator(".files-gitem")).toHaveCount(0);
  await heads.nth(1).click();
  await expect(pane.locator(".files-gitem")).toHaveText(["sim/rc_lowpass.cir"]);
  await heads.nth(1).click();
  await expect(pane.locator(".files-gitem")).toHaveCount(0);
  const stored = await page.evaluate(() => Object.keys(localStorage).filter((k) => /fold|group|files/i.test(k)));
  expect(stored).toEqual([]);
});

test("the tree lists the fixture files; hidden ones only on request", async ({ page }) => {
  const pane = await filesTab(page);
  const rows = pane.locator(".files-row");
  for (const name of ["diagrams", "rc_lowpass.cir", "board-top.png", "fp-lib-table", "sym-lib-table"]) {
    await expect(rows.filter({ hasText: name })).toHaveCount(1);
  }
  await expect(rows.filter({ hasText: "overview.mmd" })).toHaveCount(1);
  await expect(rows.filter({ hasText: "fp-info-cache" })).toHaveCount(0);
  await expect(pane.locator(".files-row .nav-ic").first()).toHaveClass(/fk-/);
  await pane.locator(".files-hidden-box").check();
  await expect(rows.filter({ hasText: "fp-info-cache" })).toHaveCount(1);
  await expect(pane.locator(".files-group").nth(4).locator(".sub")).toHaveText("3");
  await pane.locator(".files-hidden-box").uncheck();
  await expect(rows.filter({ hasText: "fp-info-cache" })).toHaveCount(0);
});

test("clicking a folder folds it; the filter narrows the tree without shortcuts", async ({ page }) => {
  const pane = await filesTab(page);
  const rows = pane.locator(".files-row");
  const docs = rows.filter({ hasText: /^docs$/ });
  await docs.click();
  await expect(rows.filter({ hasText: "overview.mmd" })).toHaveCount(0);
  await docs.click();
  await expect(rows.filter({ hasText: "overview.mmd" })).toHaveCount(1);
  const view = page.locator("#views .sel");
  const before = await view.getAttribute("data-view");
  const filter = pane.locator(".files-filter");
  await filter.fill("c5f1d");           // shortcut letters and digits inside the field
  await expect(rows.filter({ hasText: "no files" })).toHaveCount(0);
  await expect(page.locator("#views .sel")).toHaveAttribute("data-view", before!);
  await filter.fill("overview");
  await expect(rows.filter({ hasText: /overview\.mmd/ })).toHaveCount(1);
  await expect(rows.filter({ hasText: "rc_led.kicad_pcb" })).toHaveCount(0);
  await expect(rows.filter({ hasText: /^docs$/ })).toHaveCount(1);
  await expect(rows.filter({ hasText: /^diagrams$/ })).toHaveCount(1);
});

test("keys in the tree move, fold and open, and never reach the global shortcuts", async ({ page }) => {
  const pane = await filesTab(page);
  await page.evaluate(() => {
    (window as unknown as { __keys: string[] }).__keys = [];
    window.addEventListener("keydown", (e) => (window as unknown as { __keys: string[] }).__keys.push(e.key));
  });
  const tree = pane.locator(".files-tree");
  await tree.focus();
  const sel = pane.locator(".files-row.sel");
  await page.keyboard.press("ArrowDown");
  await expect(sel).toHaveCount(1);
  const first = await sel.getAttribute("data-tpath");
  await page.keyboard.press("ArrowDown");
  expect(await sel.getAttribute("data-tpath")).not.toBe(first);
  await page.keyboard.press("ArrowUp");
  await expect(sel).toHaveAttribute("data-tpath", first!);
  for (const k of ["1", "2", "3", "4", "5", "f", "c"]) await page.keyboard.press(k);
  // fold and unfold the docs folder from the keyboard
  const docs = pane.locator('.files-row[data-tpath="docs"]');
  await docs.click();                    // folds
  await tree.focus();
  await expect(pane.locator('[data-tpath="docs/diagrams"]')).toHaveCount(0);
  await page.keyboard.press("ArrowRight");
  await expect(pane.locator('[data-tpath="docs/diagrams"]')).toHaveCount(1);
  await page.keyboard.press("ArrowLeft");
  await expect(pane.locator('[data-tpath="docs/diagrams"]')).toHaveCount(0);
  await page.keyboard.press("ArrowRight");
  // Enter on a file opens it
  await pane.locator('.files-row[data-tpath="rc_led.kicad_pcb"]').click();
  await expect(page.locator('#views [data-view="pcb"]')).toHaveClass(/sel/);
  await page.locator('#views [data-view="sch"]').click();
  await tree.focus();
  await page.keyboard.press("Enter");
  await expect(page.locator('#views [data-view="pcb"]')).toHaveClass(/sel/);
  const keys = await page.evaluate(() => (window as unknown as { __keys: string[] }).__keys);
  expect(keys).toEqual([]);
});

test("files open in their views; other kinds do not change the view", async ({ page }) => {
  const pane = await filesTab(page);
  const row = (p: string) => pane.locator(`.files-row[data-tpath="${p}"]`);
  await row("rc_led.kicad_pcb").click();
  await expect(page.locator('#views [data-view="pcb"]')).toHaveClass(/sel/);
  await row("rc_led.kicad_sch").click();
  await expect(page.locator('#views [data-view="sch"]')).toHaveClass(/sel/);
  await row("sim/rc_lowpass.cir").click();
  await expect(page.locator('#views [data-view="sim"]')).toHaveClass(/sel/);
  await row("docs/diagrams/overview.mmd").click();
  await expect(page.locator('#views [data-view="diagram"]')).toHaveClass(/sel/);
  await row("renders/board-top.png").click();
  await row("fp-lib-table").click();
  await expect(page.locator('#views [data-view="diagram"]')).toHaveClass(/sel/);
});

test("a PDF, an image and another file open in a viewer, a viewer and a details panel", async ({ page }) => {
  const pane = await filesTab(page);
  const row = (p: string) => pane.locator(`.files-row[data-tpath="${p}"]`);
  const viewer = page.locator("#fileviewer");
  const requests: string[] = [];
  page.on("request", (r) => requests.push(r.url()));

  await row("reports/summary.pdf").click();
  await expect(viewer).toBeVisible();
  await expect(viewer.locator(".fv-pdf .ds-pageview canvas").first()).toBeVisible({ timeout: 20_000 });
  expect(requests.some((u) => u.includes("/api/v1/files/raw?file=reports%2Fsummary.pdf"))).toBe(true);
  await viewer.locator(".fv-close").click();
  await expect(viewer).toBeHidden();

  await row("renders/board-top.png").click();
  await expect(viewer.locator(".fv-image img")).toHaveAttribute("src", "/api/v1/files/raw?file=renders%2Fboard-top.png");
  await expect(viewer.locator(".fv-image img")).toBeVisible();
  await viewer.locator(".fv-close").click();
  await expect(viewer).toBeHidden();

  await row("fp-lib-table").click();
  await expect(viewer.locator(".fv-details")).toBeVisible();
  await expect(viewer.locator(".fv-v-name")).toHaveText("fp-lib-table");
  await expect(viewer.locator(".fv-v-path")).toHaveText("fp-lib-table");
  await expect(viewer.locator(".fv-v-size")).toHaveText(/^\d+(\.\d)? (B|KB|MB)$/);
  await expect(viewer.locator(".fv-v-date")).not.toHaveText(/^—?$/);
  await expect(viewer.locator(".fv-copy")).toBeVisible();
  await viewer.locator(".fv-close").click();
  await expect(viewer).toBeHidden();

  // an editor file closes a viewer left open
  await row("reports/summary.pdf").click();
  await expect(viewer).toBeVisible();
  await row("rc_led.kicad_pcb").click();
  await expect(viewer).toBeHidden();
});

test("details panel: Copy path toasts, Reveal errors toast and an unsupported answer hides Reveal", async ({ page }) => {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "clipboard", { value: { writeText: async (t: string) => ((window as unknown as { __clip: string }).__clip = t) }, configurable: true });
  });
  const pane = await filesTab(page);
  const viewer = page.locator("#fileviewer");
  const toast = page.locator("#toast");
  const bodies: unknown[] = [];
  let answer: { status: number; body: unknown } = { status: 403, body: { ok: false, reason: "reveal must come from the local viewer" } };
  await page.route("**/api/v1/files/reveal", (route) => {
    bodies.push(route.request().postDataJSON());
    return route.fulfill({ status: answer.status, contentType: "application/json", body: JSON.stringify(answer.body) });
  });
  await pane.locator('.files-row[data-tpath="fp-lib-table"]').click();
  await viewer.locator(".fv-copy").click();
  await expect(toast).toContainText("fp-lib-table");
  expect(await page.evaluate(() => (window as unknown as { __clip: string }).__clip)).toBe("fp-lib-table");
  await viewer.locator(".fv-reveal").click();
  await expect(toast).toHaveClass(/bad/);
  await expect(toast).toContainText("local viewer");
  expect(bodies).toEqual([{ file: "fp-lib-table" }]);
  await expect(viewer.locator(".fv-reveal")).toBeVisible();
  answer = { status: 200, body: { ok: false, reason: "reveal is unsupported on this platform" } };
  await viewer.locator(".fv-reveal").click();
  await expect(toast).toContainText("unsupported");
  await expect(viewer.locator(".fv-reveal")).toHaveCount(0);
  await pane.locator('.files-row[data-tpath="sym-lib-table"]').click();
  await expect(viewer.locator(".fv-v-name")).toHaveText("sym-lib-table");
  await expect(viewer.locator(".fv-reveal")).toHaveCount(0);
  await expect(viewer.locator(".fv-copy")).toBeVisible();
});

test("a file created while the tab is open appears without a reload", async ({ page }) => {
  const pane = await filesTab(page);
  const dir: string = (await (await page.request.get("/api/v1/project")).json()).path;
  const name = `live-${Date.now()}.md`;
  await expect(pane.locator(".files-row", { hasText: name })).toHaveCount(0);
  fs.writeFileSync(`${dir}/${name}`, "hello\n");
  try {
    await expect(pane.locator(".files-row", { hasText: name })).toHaveCount(1, { timeout: 15_000 });
  } finally {
    fs.rmSync(`${dir}/${name}`, { force: true });
  }
});
