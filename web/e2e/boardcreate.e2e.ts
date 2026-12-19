// Update PCB on a project that has a schematic and no board: the dialog offers
// to create <project>.kicad_pcb (cancel writes nothing), and creating lists the
// board under BOARDS and opens it. Undo in the PCB view takes the creation
// back, redo restores it.

import { expect, open, test } from "./helpers";

test("Update PCB creates the missing board; cancel writes nothing", async ({ page }) => {
  await open(page, "sch");
  const home: string = (await (await page.request.get("/api/v1/project")).json()).path;
  const nav = page.locator("#nav");
  const dlg = page.locator("#board-sync");
  const boards = async () =>
    ((await (await page.request.get("/api/v1/project")).json()).files as { path: string }[]).filter((f) => f.path.endsWith(".kicad_pcb"));
  try {
    await nav.locator(".nav-filter").fill("noboard");
    // the project is named after its noboard.kicad_pro, not after its folder noboard_proj
    await nav.locator('.nav-project[data-project$="/noboard_proj"]').click();
    await expect(nav.locator(".nav-head b")).toHaveText("noboard");
    await expect(nav.locator('[data-file$=".kicad_pcb"]')).toHaveCount(0);

    // F8 offers the file instead of a dead-end toast; every way out writes nothing
    for (const out of ["Escape", "cancel", "close", "backdrop"]) {
      await page.locator("body").press("F8");
      await expect(dlg).toBeVisible();
      await expect(dlg.locator(".bs-target")).toHaveText("noboard.kicad_pcb");
      await expect(dlg.locator(".bs-missing")).toContainText("R1: no footprint assigned");
      await expect(dlg.locator("[data-apply]")).toBeEnabled();
      await expect(dlg.locator(".dlg-foot [data-close]")).toBeFocused();
      if (out === "Escape") await page.keyboard.press("Escape");
      else if (out === "cancel") await dlg.locator(".dlg-foot [data-close]").click();
      else if (out === "close") await dlg.locator(".dlg-head [data-close]").click();
      else await dlg.click({ position: { x: 4, y: 4 } });
      await expect(dlg).toBeHidden();
      expect(await boards()).toEqual([]);
    }
    await expect(page.locator("#toast")).not.toContainText("no board file");

    // confirm: the board is listed under BOARDS and open in the PCB view
    await page.locator("body").press("F8");
    await dlg.locator("[data-apply]").click();
    await expect(dlg).toBeHidden();
    await expect(nav.locator('[data-file="noboard.kicad_pcb"]')).toBeVisible();
    await expect(page.locator('#views [data-view="pcb"]')).toHaveClass(/sel/);
    await expect(page.locator("#file")).toHaveValue("noboard.kicad_pcb");
    expect((await boards()).map((f) => f.path)).toEqual(["noboard.kicad_pcb"]);

    // undo in the PCB view: the file is gone, the view is empty and says so
    const hint = page.locator("#st-hint");
    await page.locator("body").press("ControlOrMeta+z");
    await expect(hint).toContainText("undo create-board, noboard.kicad_pcb removed");
    await expect(page.locator("#toast")).not.toContainText("edit failed");
    await expect(nav.locator('[data-file$=".kicad_pcb"]')).toHaveCount(0);
    await expect(page.locator('#views [data-view="pcb"]')).toHaveClass(/sel/);
    expect(await boards()).toEqual([]);

    // with the board gone, F8 offers to create it again
    await page.locator("body").press("F8");
    await expect(dlg.locator(".bs-target")).toHaveText("noboard.kicad_pcb");
    await page.keyboard.press("Escape");
    await expect(dlg).toBeHidden();
    expect(await boards()).toEqual([]);

    // redo from the same view: the board is back on disk, listed and open
    await page.locator("body").press("ControlOrMeta+Shift+z");
    await expect(hint).toContainText("noboard.kicad_pcb is back");
    await expect(nav.locator('[data-file="noboard.kicad_pcb"]')).toBeVisible();
    await expect(page.locator("#file")).toHaveValue("noboard.kicad_pcb");
    expect((await boards()).map((f) => f.path)).toEqual(["noboard.kicad_pcb"]);
    await expect(page.locator("#toast")).not.toContainText("edit failed");
  } finally {
    await page.request.post("/api/v1/project/open", { data: { path: home } });
  }
});
