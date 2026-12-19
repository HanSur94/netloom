// The in-app agent's pointer: it sits on the canvas spot of an activity place, on the view
// tab or pane control that leads there when the place is off screen, and navigates only when
// its tag is clicked. Activity rows come from a stubbed push channel (see stubActivity).

import type { Page } from "@playwright/test";
import { at, emitActivity, expect, footprint, open, pcb, sch, stubActivity, symbol, test } from "./helpers";

const POINTER = ".agent-pointer";

/** Top-left of the pointer element: the arrow's tip. */
async function tip(page: Page): Promise<[number, number]> {
  const b = (await page.locator(POINTER).boundingBox())!;
  return [b.x, b.y];
}

/** The pointer settles (it glides) at a client point, within a few pixels. */
async function expectTipAt(page: Page, [x, y]: [number, number]): Promise<void> {
  await expect
    .poll(async () => {
      const [px, py] = await tip(page);
      return Math.hypot(px - x, py - y);
    })
    .toBeLessThan(6);
}

/** The pointer settles inside an element's rectangle. */
async function expectTipOn(page: Page, selector: string): Promise<void> {
  const r = (await page.locator(selector).first().boundingBox())!;
  await expect
    .poll(async () => {
      const [px, py] = await tip(page);
      return px >= r.x - 1 && px <= r.x + r.width + 1 && py >= r.y - 1 && py <= r.y + r.height + 1;
    })
    .toBe(true);
}

test("the pointer lands on a schematic point; strip and feed show the work", async ({ page }) => {
  await stubActivity(page);
  await open(page, "sch");
  await expect(page.locator(POINTER)).toHaveCount(0);
  const c1 = symbol(await sch(page), "C1");
  const pt: [number, number] = [c1.at[0], c1.at[1]];
  await emitActivity(page, { tool: "place_symbol", label: "placing R9", place: { tag: "Placing R9", view: "sch", at: pt } });
  await expect(page.locator(POINTER)).toBeVisible();
  await expect(page.locator(`${POINTER} .agent-tag`)).toHaveText("placing R9");
  await expectTipAt(page, await at(page, "sch", pt));
  await expect(page.locator("#agent-strip")).toBeVisible();
  await expect(page.locator("#agent-strip")).toContainText("placing R9");
  // a place on screen has nothing to navigate to: the tag is no link
  await expect(page.locator(`${POINTER} .agent-tag.link`)).toHaveCount(0);
});

test("a board place lands on the board; from the schematic it sits on the board tab and only a click navigates", async ({ page }) => {
  await stubActivity(page);
  await open(page, "pcb");
  const r1 = footprint(await pcb(page), "R1");
  const pt: [number, number] = [r1.at[0], r1.at[1]];
  const row = { tool: "move_footprint", label: "moving R1", place: { tag: "Moving R1", view: "pcb", at: pt } };
  await emitActivity(page, row);
  await expectTipAt(page, await at(page, "pcb", pt));

  // the same place while the schematic is shown: on the board tab, no view switch by itself
  await page.locator("body").press("1");
  await expect(page.locator('#views [data-view="sch"]')).toHaveClass(/sel/);
  await emitActivity(page, row);
  await expect(page.locator(`${POINTER} .agent-tag.link`)).toBeVisible();
  await expectTipOn(page, '#views [data-view="pcb"]');
  await page.waitForTimeout(500);
  await expect(page.locator('#views [data-view="sch"]')).toHaveClass(/sel/);
  await expect(page.locator('#views [data-view="pcb"]')).not.toHaveClass(/sel/);

  await page.locator(`${POINTER} .agent-tag.link`).click();
  await expect(page.locator('#views [data-view="pcb"]')).toHaveClass(/sel/);
});

test("a checks place with the pane closed sits on the Checks control and opens nothing", async ({ page }) => {
  await stubActivity(page);
  await open(page, "sch");
  await expect(page.locator('#bottom .checks[data-for="sch"]')).toBeHidden();
  await emitActivity(page, { tool: "run_erc", label: "running ERC", place: { tag: "sch", pane: "checks" } });
  await expect(page.locator(POINTER)).toBeVisible();
  await expect(page.locator(`${POINTER} .agent-tag`)).toHaveText("running ERC: Checks (ERC/DRC)");
  await expectTipOn(page, '[data-ws="sch"] [data-act="erc"]');
  await page.waitForTimeout(500);
  await expect(page.locator('#bottom .checks[data-for="sch"]')).toBeHidden();
});

test("a checks place in the PCB view sits on the DRC button, not at the window corner", async ({ page }) => {
  await stubActivity(page);
  await open(page, "pcb");
  await emitActivity(page, { tool: "run_kicad_drc", label: "running DRC", place: { tag: "checks", pane: "checks" } });
  await expect(page.locator(POINTER)).toBeVisible();
  await expectTipOn(page, '[data-ws="pcb"] [data-act="drc"]');
});

/** Stubs the check endpoints (no kicad-cli needed) and counts the runs the app starts. */
async function stubChecks(page: Page): Promise<{ runs: () => number }> {
  let n = 0;
  await page.route(/\/api\/v1\/(sch\/erc|pcb\/drc)$/, (route) => {
    n++;
    return route.fulfill({ json: { violations: [], errors: 0, warnings: 0 } });
  });
  return { runs: () => n };
}

for (const [view, act, kind] of [["sch", "erc", "ERC"], ["pcb", "drc", "DRC"]] as const) {
  test(`clicking the tag of a checks place starts no ${kind} run; it only brings back shown results (${view})`, async ({ page }) => {
    const checks = await stubChecks(page);
    await stubActivity(page);
    await open(page, view);
    const pane = page.locator(`#bottom .checks[data-for="${view}"]`);
    const row = { tool: "run_check", label: `running ${kind}`, place: { tag: view, pane: "checks" } };

    // closed, no results: the tag click does nothing
    await emitActivity(page, row);
    await expectTipOn(page, `[data-ws="${view}"] [data-act="${act}"]`);
    await page.locator(`${POINTER} .agent-tag.link`).click();
    await page.waitForTimeout(500);
    await expect(pane).toBeHidden();
    expect(checks.runs()).toBe(0);

    // results shown, then closed with ×: the tag click shows them again without a new run
    await page.locator(`[data-ws="${view}"] [data-act="${act}"]`).click();
    await expect(pane).toContainText(/0 errors, 0 warnings/);
    expect(checks.runs()).toBe(1);
    await pane.locator("[data-close]").click();
    await expect(pane).toBeHidden();
    await emitActivity(page, row);
    await page.locator(`${POINTER} .agent-tag.link`).click();
    await expect(pane).toBeVisible();
    await expect(pane).toContainText(/0 errors, 0 warnings/);
    expect(checks.runs()).toBe(1);
  });
}

test("an event without a place keeps the position; the pointer goes two seconds after idle", async ({ page }) => {
  await stubActivity(page);
  await open(page, "sch");
  const c1 = symbol(await sch(page), "C1");
  const pt: [number, number] = [c1.at[0], c1.at[1]];
  await emitActivity(page, { tool: "a", label: "first", place: { tag: "First", view: "sch", at: pt } });
  const target = await at(page, "sch", pt);
  await expectTipAt(page, target);
  await emitActivity(page, { tool: "b", label: "thinking", place: { tag: "Thinking", keep: true } });
  await expect(page.locator(`${POINTER} .agent-tag`)).toHaveText("thinking");
  await expectTipAt(page, target);
  // still there between tool calls
  await page.waitForTimeout(2500);
  await expect(page.locator(POINTER)).toBeVisible();

  await emitActivity(page, { idle: true });
  await expect(page.locator("#agent-strip")).toContainText("agent idle");
  await page.waitForTimeout(1200);
  await expect(page.locator(POINTER)).toBeVisible();
  await expect(page.locator(POINTER)).toHaveCount(0, { timeout: 2000 });
});
