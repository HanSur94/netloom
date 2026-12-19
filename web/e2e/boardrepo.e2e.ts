// BoardRepo, offline: a link pasted into the projects pane opens the cached board
// (a recorded copy of scottbez1/smartknob, e2e/fixtures/boardrepo, served from a temp
// cache by serve.py) as a read-only preview with working schematic, PCB and 3D views;
// "Clone to edit" turns it into an editable project; with web access off the field
// explains why and sends nothing. No external host is ever requested.

import { rmSync } from "node:fs";
import { dirname, join } from "node:path";
import type { Page } from "@playwright/test";
import { expect, open, pcb, sch, test } from "./helpers";

// the cached version is named, so no request to BoardRepo is needed to resolve "latest"
const LINK = "https://boardrepo.com/scottbez1/smartknob@1";
const BANNER = /^Preview of scottbez1\/smartknob v1, Apache-2\.0 by Scott Bezek/;

const projectInfo = async (page: Page) => (await page.request.get("/api/v1/project")).json();
const setWeb = (page: Page, enabled: boolean) => page.request.post("/api/v1/settings", { data: { web: { enabled } } });

/** Collects every request that leaves for a host other than the test server. */
function watchExternal(page: Page): string[] {
  const external: string[] = [];
  page.on("request", (r) => {
    const u = new URL(r.url());
    if (!["127.0.0.1", "localhost"].includes(u.hostname) && u.protocol.startsWith("http")) external.push(r.url());
  });
  return external;
}

test("a pasted link opens a read-only preview, which clones into an editable project", async ({ page }) => {
  test.setTimeout(180_000);
  const external = watchExternal(page);
  const autosaves: string[] = [];
  page.on("request", (r) => { if (r.method() !== "GET" && r.url().includes("/api/v1/autosave")) autosaves.push(`${r.method()} ${r.url()}`); });
  await open(page, "sch");
  const home: string = (await projectInfo(page)).path;
  let cloned = "";
  let clonedName = "";
  try {
    // ---- paste the link ---- //
    const nav = page.locator("#nav");
    await nav.locator('input[aria-label="BoardRepo link"]').fill(LINK);
    await nav.locator(".nav-br-go").click();
    const banner = page.locator("#boardrepo-preview");
    await expect(banner).toBeVisible({ timeout: 60_000 });
    await expect(banner.locator(".pb-main")).toHaveText(BANNER);
    await expect(banner.locator('[data-pb="clone"]')).toHaveText("Clone to edit");
    await expect(page.locator("#live")).toContainText("read-only");
    expect((await projectInfo(page)).preview).toBeTruthy();

    // ---- its schematic, board and 3D view open ---- //
    await expect(page.locator('[data-ws="sch"] canvas').first()).toBeVisible();
    const files = ((await projectInfo(page)).files as { path: string }[]).map((f) => f.path);
    const schFile = files.find((f) => f.endsWith(".kicad_sch"))!;
    const pcbFile = files.find((f) => f.endsWith(".kicad_pcb"))!;
    expect((await sch(page, schFile)).symbols.length).toBeGreaterThan(0);
    await page.locator('#views [data-view="pcb"]').click();
    await expect(page.locator('#views [data-view="pcb"]')).toHaveClass(/sel/);
    await expect(page.locator('[data-ws="pcb"] canvas').first()).toBeVisible();
    expect((await pcb(page, pcbFile)).footprints.length).toBeGreaterThan(0);
    await page.locator('#views [data-view="3d"]').click();
    await expect(page.locator('#views [data-view="3d"]')).toHaveClass(/sel/);
    if ((await projectInfo(page)).tools.kicad_cli) {
      await expect(page.locator("#st-hint")).toContainText("3D view", { timeout: 120_000 });
      await expect(page.locator('[data-ws="3d"] .view3d canvas')).toBeVisible();
    }

    // ---- editing is off, nothing is autosaved ---- //
    await page.locator('#views [data-view="sch"]').click();
    const wire = page.locator('[data-ws="sch"] [data-tool="wire"]');
    await expect(wire).toHaveAttribute("aria-disabled", "true");
    await expect(page.locator('[data-ws="sch"] [data-act="undo"]')).toHaveAttribute("aria-disabled", "true");
    await wire.click({ force: true });
    await expect(wire).not.toHaveClass(/sel/);
    await page.locator('#views [data-view="pcb"]').click();
    await expect(page.locator('[data-ws="pcb"] [data-tool="route"]')).toHaveAttribute("aria-disabled", "true");
    const refused = await page.request.post("/api/v1/sch/commands", { data: { file: schFile, commands: [{ op: "add-wire", points: [[20, 30], [30, 30]] }] } });
    expect(refused.status()).toBe(409);
    await page.waitForTimeout(3000); // longer than the autosave delay
    expect(autosaves, "no draft is posted for a preview").toEqual([]);

    // ---- clone it ---- //
    await banner.locator('[data-pb="clone"]').click();
    const dlg = page.locator('.dlg[aria-labelledby="clone-title"]');
    await expect(dlg).toBeVisible();
    await expect(dlg.locator('input[name="name"]')).toHaveValue("smartknob");
    const roots = await dlg.locator('select[name="root"] option').allTextContents();
    expect(roots.length).toBeGreaterThan(0);
    await expect(dlg.locator('select[name="root"]')).toHaveValue(roots[0]);
    await expect(dlg.locator('input[name="git"]')).toBeChecked();
    await expect(dlg).toContainText("Create a git repository with the original as the first commit");
    await dlg.locator('input[name="name"]').fill("smartknob-e2e");
    await dlg.locator("[data-go]").click();
    await expect(banner).toBeHidden({ timeout: 60_000 });
    await expect(page.locator("#project-origin .origin-board")).toHaveText("scottbez1/smartknob v1");
    const info = await projectInfo(page);
    cloned = info.path;
    clonedName = info.project;
    expect(info.preview).toBeFalsy();
    expect(cloned).not.toBe(home);

    // ---- an edit in the clone is accepted ---- //
    const cloneSch = (info.files as { path: string }[]).find((f) => f.path.endsWith(".kicad_sch"))!.path;
    const edit = await page.request.post("/api/v1/sch/commands", { data: { file: cloneSch, actor: "you", commands: [{ op: "add-wire", points: [[20, 30], [30, 30]] }] } });
    expect(edit.status()).toBe(200);
    await page.request.post("/api/v1/sch/commands", { data: { file: cloneSch, commands: [{ op: "undo" }] } });
    expect(external, "no request left the test server").toEqual([]);
  } finally {
    // the other specs share the server: back to the sample project, the clone away
    if (cloned) {
      await page.request.post("/api/v1/project/open", { data: { path: home } });
      const gone = await page.request.post("/api/v1/project/delete", { data: { path: cloned, name: clonedName } });
      expect(gone.status(), "the clone is moved to the trash").toBe(200);
      // the new-project folder is expected to be empty by the specs that follow
      rmSync(join(dirname(cloned), ".netloom-trash"), { recursive: true, force: true });
    } else if ((await projectInfo(page)).preview) {
      await page.request.post("/api/v1/boardrepo/preview-close", { data: {} });
    }
  }
});

test("with web access off the field explains why and sends no request", async ({ page }) => {
  const opens: string[] = [];
  await page.route("**/api/v1/boardrepo/preview-open", (route) => { opens.push(route.request().url()); void route.continue(); });
  await open(page, "sch");
  await setWeb(page, false);
  try {
    await page.reload();
    await expect(page.locator("#live")).toContainText("live");
    const nav = page.locator("#nav");
    await nav.locator('input[aria-label="BoardRepo link"]').fill(LINK);
    await expect(nav.locator(".nav-br-hint")).toContainText("needs web access");
    await expect(nav.locator(".nav-br-hint")).toContainText("Settings");
    await nav.locator(".nav-br-go").click({ force: true });
    await page.waitForTimeout(500);
    expect(opens).toEqual([]);
    await expect(page.locator("#boardrepo-preview")).toBeHidden();
    expect((await projectInfo(page)).preview).toBeFalsy();
  } finally {
    await setWeb(page, true);
  }
});
