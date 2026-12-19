// Left pane width handle: drag, limits, persistence, reset, aria, keyboard, fold.

import { expect, open, test } from "./helpers";

const navWidth = async (page: import("@playwright/test").Page) => Math.round((await page.locator("#nav").boundingBox())!.width);

test("the left pane width follows the handle, is remembered and resets", async ({ page }) => {
  await open(page, "sch");
  const handle = page.locator("#nav-resize");
  await expect(handle).toHaveAttribute("role", "separator");
  await expect(handle).toHaveAttribute("aria-orientation", "vertical");
  await expect(handle).toHaveAttribute("aria-valuenow", "248");
  await expect(handle).toHaveAttribute("aria-valuemin", "180");
  const win = page.viewportSize()!.width;
  await expect(handle).toHaveAttribute("aria-valuemax", String(Math.floor(win * 0.45)));
  expect(await navWidth(page)).toBe(248);
  await expect(handle).toHaveCSS("cursor", "col-resize");

  const box = (await handle.boundingBox())!;
  const y = box.y + box.height / 2;
  const x = box.x + box.width / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x + 100, y, { steps: 5 });
  expect(await navWidth(page)).toBe(348); // live, before release
  await page.mouse.up();
  await expect(handle).toHaveAttribute("aria-valuenow", "348");

  // limits
  await page.mouse.move(x + 100, y);
  await page.mouse.down();
  await page.mouse.move(2000, y, { steps: 3 });
  expect(await navWidth(page)).toBe(Math.floor(win * 0.45));
  await page.mouse.move(0, y, { steps: 3 });
  expect(await navWidth(page)).toBe(180);
  await page.mouse.move(x + 100, y, { steps: 3 });
  await page.mouse.up();
  await expect(handle).toHaveAttribute("aria-valuenow", "348");

  await page.reload();
  await expect(page.locator("#live")).toContainText("live");
  expect(await navWidth(page)).toBe(348);
  await expect(handle).toHaveAttribute("aria-valuenow", "348");

  await handle.dblclick();
  expect(await navWidth(page)).toBe(248);
  await expect(handle).toHaveAttribute("aria-valuenow", "248");
});

test("a bad stored width falls back or is clamped", async ({ page }) => {
  // only on the first load: the reload below must see the value the test stores
  await page.addInitScript(() => {
    if (localStorage.getItem("netloom.nav.w") === null) localStorage.setItem("netloom.nav.w", "banana");
  });
  await open(page, "sch");
  expect(await navWidth(page)).toBe(248);
  await page.evaluate(() => localStorage.setItem("netloom.nav.w", "10"));
  await page.reload();
  await expect(page.locator("#live")).toContainText("live");
  expect(await navWidth(page)).toBe(180);
});

test("the keyboard resizes the pane", async ({ page }) => {
  await open(page, "sch");
  const handle = page.locator("#nav-resize");
  await handle.focus();
  await page.keyboard.press("ArrowRight");
  await expect(handle).toHaveAttribute("aria-valuenow", "264");
  await page.keyboard.press("Shift+ArrowRight");
  await expect(handle).toHaveAttribute("aria-valuenow", "328");
  await page.keyboard.press("ArrowLeft");
  await expect(handle).toHaveAttribute("aria-valuenow", "312");
  expect(await navWidth(page)).toBe(312);
  await page.keyboard.press("Home");
  await expect(handle).toHaveAttribute("aria-valuenow", "248");
  for (let i = 0; i < 3; i++) await page.keyboard.press("Shift+ArrowLeft");
  await expect(handle).toHaveAttribute("aria-valuenow", "180");
});

test("the limits follow the window; folding keeps the width", async ({ page }) => {
  await open(page, "sch");
  const handle = page.locator("#nav-resize");
  await handle.focus();
  await page.keyboard.press("Shift+ArrowRight");
  await expect(handle).toHaveAttribute("aria-valuenow", "312");
  await page.locator("#nav-btn").click();
  await expect(page.locator("#nav")).toBeHidden();
  await expect(handle).toBeHidden();
  await page.locator("#nav-btn").click();
  await expect(handle).toBeVisible();
  expect(await navWidth(page)).toBe(312);
  await page.setViewportSize({ width: 800, height: 700 });
  await expect(handle).toHaveAttribute("aria-valuemax", "360");
  await expect(handle).toHaveAttribute("aria-valuenow", "312");
  await page.setViewportSize({ width: 600, height: 700 });
  await expect(handle).toBeHidden();
  await expect(page.locator("#nav")).toBeHidden();
});

// ---- right dock, Parts drawer and Agent panel ------------------------------------

type Pg = import("@playwright/test").Page;
const widthOf = async (page: Pg, sel: string) => Math.round((await page.locator(sel).boundingBox())!.width);

/** Drags a left-edge handle by dx pixels (negative = wider); returns the width of `measure` before release. */
async function dragBy(page: Pg, handle: string, dx: number, measure: string) {
  const box = (await page.locator(handle).boundingBox())!;
  const x = box.x + box.width / 2;
  const y = box.y + box.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x + dx, y, { steps: 5 });
  const live = await widthOf(page, measure);
  await page.mouse.up();
  return live;
}

for (const ws of ["sch", "pcb", "sim"] as const) {
  test(`the ${ws} dock follows its handle, Parts follows the dock`, async ({ page }) => {
    await open(page, ws);
    const handle = page.locator("#dock-resize");
    const dock = `[data-ws="${ws}"] .dock-col`;
    await expect(handle).toBeVisible();
    await expect(handle).toHaveAttribute("role", "separator");
    await expect(handle).toHaveAttribute("aria-orientation", "vertical");
    await expect(handle).toHaveAttribute("aria-valuenow", "336");
    await expect(handle).toHaveAttribute("aria-valuemin", "240");
    await expect(handle).toHaveCSS("cursor", "col-resize");
    expect(await widthOf(page, dock)).toBe(336);

    expect(await dragBy(page, "#dock-resize", -60, dock)).toBe(396);
    await expect(handle).toHaveAttribute("aria-valuenow", "396");

    // the Parts drawer has the dock's width, and the same handle resizes it
    await page.locator("#parts-btn").click();
    await expect(page.locator("#parts")).toBeVisible();
    expect(await widthOf(page, "#parts")).toBe(396);
    expect(await dragBy(page, "#dock-resize", 50, "#parts")).toBe(346);
    await page.locator("#parts-btn").click();
    expect(await widthOf(page, dock)).toBe(346);

    await page.reload();
    await expect(page.locator("#live")).toContainText("live");
    expect(await widthOf(page, dock)).toBe(346);
    await handle.dblclick();
    expect(await widthOf(page, dock)).toBe(336);
    await expect(handle).toHaveAttribute("aria-valuenow", "336");
  });
}

test("the dock keeps the canvas free, takes keys, folds away and returns", async ({ page }) => {
  await open(page, "sch");
  const handle = page.locator("#dock-resize");
  const dock = '[data-ws="sch"] .dock-col';
  const max = Number(await handle.getAttribute("aria-valuemax"));
  expect(page.viewportSize()!.width - (await widthOf(page, "#nav")) - max).toBeGreaterThanOrEqual(360);
  await dragBy(page, "#dock-resize", -2000, dock);
  expect(await widthOf(page, dock)).toBe(max);
  await dragBy(page, "#dock-resize", 4000, dock);
  expect(await widthOf(page, dock)).toBe(240);

  await handle.focus();
  await page.keyboard.press("ArrowLeft"); // the left edge moves left: wider
  await expect(handle).toHaveAttribute("aria-valuenow", "256");
  await page.keyboard.press("Shift+ArrowLeft");
  await expect(handle).toHaveAttribute("aria-valuenow", "320");
  await page.keyboard.press("ArrowRight");
  await expect(handle).toHaveAttribute("aria-valuenow", "304");
  await page.keyboard.press("Shift+ArrowRight");
  await expect(handle).toHaveAttribute("aria-valuenow", "240");
  await page.keyboard.press("Home");
  await expect(handle).toHaveAttribute("aria-valuenow", "336");
  await page.keyboard.press("ArrowLeft");
  await expect(handle).toHaveAttribute("aria-valuenow", "352");

  await page.locator("#dock-props").click();
  await expect(page.locator(dock)).toBeHidden();
  await expect(handle).toBeHidden();
  await page.locator("#dock-props").click();
  await expect(handle).toBeVisible();
  expect(await widthOf(page, dock)).toBe(352);
});

test("Properties, Parts and the Agent share one width and one handle", async ({ page }) => {
  await open(page, "sch");
  const dock = '[data-ws="sch"] .dock-col';
  const handle = page.locator("#dock-resize");
  await expect(page.locator("#chat-resize")).toHaveCount(0);
  await page.locator("#chat-btn").click();
  await expect(handle).toBeVisible();
  expect(await widthOf(page, "#chat")).toBe(336);

  // widened on the Agent: every other panel is as wide, and none shows beside another
  expect(await dragBy(page, "#dock-resize", -120, "#chat")).toBe(456);
  expect(await page.locator("#chat").evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0);
  expect(await widthOf(page, "#dock-tabs")).toBe(456);
  await page.locator("#parts-btn").click();
  expect(await widthOf(page, "#parts")).toBe(456);
  await page.locator("#dock-props").click();
  expect(await widthOf(page, dock)).toBe(456);

  // widened on Properties: the Agent follows
  await dragBy(page, "#dock-resize", -40, dock);
  await page.locator("#chat-btn").click();
  expect(await widthOf(page, "#chat")).toBe(496);
  expect(await page.evaluate(() => [localStorage.getItem("netloom.chat.w"), localStorage.getItem("netloom.dock.w")])).toEqual([null, "496"]);
});

test("an Agent width stored by an older version becomes the shared width", async ({ page }) => {
  await open(page, "sch");
  await page.evaluate(() => {
    localStorage.setItem("netloom.chat.w", "520");
    localStorage.setItem("netloom.dock.w", "376");
  });
  await page.reload();
  await expect(page.locator("#live")).toContainText("live");
  expect(await widthOf(page, '[data-ws="sch"] .dock-col')).toBe(520);
  await page.locator("#chat-btn").click();
  expect(await widthOf(page, "#chat")).toBe(520);
  expect(await page.evaluate(() => [localStorage.getItem("netloom.chat.w"), localStorage.getItem("netloom.dock.w")])).toEqual([null, "520"]);
});

test("at the overlay breakpoint no dock or Agent handle shows", async ({ page }) => {
  await open(page, "sch");
  await page.setViewportSize({ width: 860, height: 700 });
  await expect(page.locator("#dock-resize")).toBeHidden();
  await page.locator("#chat-btn").click();
  await expect(page.locator("#chat")).toBeVisible();
  await expect(page.locator("#dock-resize")).toBeHidden();
  expect(await widthOf(page, "#chat")).toBe(300);
});
