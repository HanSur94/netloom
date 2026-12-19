// BoardRepo search in the projects pane: typing a name lists the boards the (mocked) search
// route answers, choosing one opens the cached recorded board as a read-only preview, and
// "Clone to edit" makes it an editable project. Only the search route is mocked, with hits
// shaped as the server sends them; preview and clone use the recorded cache. No external host.

import { rmSync } from "node:fs";
import { dirname, join } from "node:path";
import type { Page } from "@playwright/test";
import { expect, open, test } from "./helpers";

const mark = (v: string) => `[UNTRUSTED BOARDREPO DATA: ${v}]`;
const HIT = {
  owner: mark("scottbez1"), board: mark("smartknob"), title: mark("SmartKnob View"),
  description: mark("Haptic input knob"), version: mark("1"), link: "boardrepo.com/scottbez1/smartknob",
};
const LINK = "https://boardrepo.com/scottbez1/smartknob@1";
const BANNER = /^Preview of scottbez1\/smartknob v1/;

const projectInfo = async (page: Page) => (await page.request.get("/api/v1/project")).json();
const mockSearch = (page: Page, hits: unknown[], queries: string[] = []) =>
  page.route("**/api/v1/boardrepo/search", (route) => {
    queries.push(route.request().postDataJSON().query);
    void route.fulfill({ json: { ok: true, hits } });
  });

function watchExternal(page: Page): string[] {
  const external: string[] = [];
  page.on("request", (r) => {
    const u = new URL(r.url());
    if (!["127.0.0.1", "localhost"].includes(u.hostname) && u.protocol.startsWith("http")) external.push(r.url());
  });
  return external;
}

test("a searched board opens as a read-only preview and clones into an editable project", async ({ page }) => {
  test.setTimeout(180_000);
  const external = watchExternal(page);
  const queries: string[] = [];
  await mockSearch(page, [HIT], queries);
  await open(page, "sch");
  const home: string = (await projectInfo(page)).path;
  let cloned = "";
  let clonedName = "";
  try {
    const nav = page.locator("#nav");
    const link = nav.locator('input[aria-label="BoardRepo link"]');
    await nav.locator('input[aria-label="Search BoardRepo"]').fill("smartknob");
    const hit = nav.locator(".nav-brs-hit");
    await expect(hit).toHaveCount(1);
    await expect(hit.locator(".nav-brs-name")).toHaveText(`${mark("scottbez1")}/${mark("smartknob")}`);
    await expect(hit).toContainText("Haptic input knob");
    expect(queries).toEqual(["smartknob"]);
    await hit.click();
    const banner = page.locator("#boardrepo-preview");
    await expect(banner).toBeVisible({ timeout: 60_000 });
    await expect(banner.locator(".pb-main")).toHaveText(/^Preview of scottbez1\/smartknob v1/);
    await expect(link).toHaveValue("");
    await banner.locator('[data-pb="clone"]').click();
    const dlg = page.locator('.dlg[aria-labelledby="clone-title"]');
    await expect(dlg).toBeVisible();
    await dlg.locator('input[name="name"]').fill("smartknob-search-e2e");
    await dlg.locator("[data-go]").click();
    await expect(banner).toBeHidden({ timeout: 60_000 });
    const info = await projectInfo(page);
    cloned = info.path;
    clonedName = info.project;
    expect(info.preview).toBeFalsy();
    await expect(link).toHaveValue("");
    expect(external, "no request left the test server").toEqual([]);
  } finally {
    if (cloned) {
      await page.request.post("/api/v1/project/open", { data: { path: home } });
      await page.request.post("/api/v1/project/delete", { data: { path: cloned, name: clonedName } });
      rmSync(join(dirname(cloned), ".netloom-trash"), { recursive: true, force: true });
    } else if ((await projectInfo(page)).preview) {
      await page.request.post("/api/v1/boardrepo/preview-close", { data: {} });
    }
  }
});

test("a search without hits says so and the link field still opens a preview", async ({ page }) => {
  test.setTimeout(120_000);
  const external = watchExternal(page);
  await mockSearch(page, []);
  await open(page, "sch");
  try {
    const nav = page.locator("#nav");
    await nav.locator('input[aria-label="Search BoardRepo"]').fill("zzzz");
    await expect(nav.locator(".nav-brs-status")).toContainText("No boards found");
    await nav.locator('input[aria-label="BoardRepo link"]').fill(LINK);
    await nav.locator(".nav-br-go").click();
    await expect(page.locator("#boardrepo-preview .pb-main")).toHaveText(BANNER, { timeout: 60_000 });
    expect(external).toEqual([]);
  } finally {
    if ((await projectInfo(page)).preview) await page.request.post("/api/v1/boardrepo/preview-close", { data: {} });
  }
});
