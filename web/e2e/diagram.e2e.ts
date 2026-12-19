// Mermaid diagrams: "Open as a tab" on a chat diagram saves docs/diagrams/<name>.mmd
// and shows it in the diagram view (source left, live preview right).

import { appendFileSync, existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { expect, open, test } from "./helpers";

const SRC = "---\ntitle: Größe für Tests\n---\ngraph TD\n  A-->B\n";
const FILE = "docs/diagrams/groesse-fuer-tests.mmd";

async function project(page: import("@playwright/test").Page): Promise<string> {
  return (await (await page.request.get("/api/v1/project")).json()).path;
}

const say = (root: string, id: string, text: string) => {
  mkdirSync(join(root, ".netloom"), { recursive: true });
  appendFileSync(join(root, ".netloom", "chat.jsonl"), JSON.stringify({ ts: "2026-10-25 10:00:00", role: "agent", id, text }) + "\n");
};

test("a chat diagram opens as a tab, can be edited and saved, and survives a reload", async ({ page }) => {
  const libRequests: string[] = [];
  page.on("request", (r) => {
    if (r.url().endsWith("/mermaid.min.js")) libRequests.push(r.url());
  });
  const root = await project(page);
  mkdirSync(join(root, ".netloom"), { recursive: true });
  writeFileSync(join(root, ".netloom", "chat.jsonl"), ""); // earlier tests left messages, some with diagrams
  await open(page, "sch");
  expect(libRequests).toEqual([]);
  say(root, "dg1", "Here:\n```mermaid\n" + SRC + "```\nand a broken one\n```mermaid\nthis is not a diagram\n```");
  await page.locator("body").press("c");
  // this test's own message: the chat may show others
  const panel = page.locator("#chat .ch-msg.them", { hasText: "and a broken one" });
  const good = panel.locator(".ch-mermaid", { has: page.locator("svg") });
  await expect(good).toHaveCount(1);
  await expect(panel.locator(".ch-mermaid .ch-mm-err")).toHaveCount(1);
  // only the drawn diagram offers the action
  await expect(panel.locator("[data-mm-open]")).toHaveCount(1);
  await expect(good.locator("[data-mm-open]")).toHaveText("Open as a tab");

  await good.locator("[data-mm-open]").click();
  await expect(page.locator('#views [data-view="diagram"]')).toHaveClass(/sel/);
  const file = join(root, FILE);
  await expect.poll(() => existsSync(file)).toBe(true);
  expect(readFileSync(file, "utf8")).toBe(SRC);
  const ws = page.locator('[data-ws="diagram"]');
  await expect(ws.locator(".dg-file")).toHaveValue(FILE);
  await expect(ws.locator(".dg-src")).toHaveValue(SRC);
  await expect(ws.locator(".dg-preview svg")).toHaveCount(1);

  // editing updates the preview, saving writes the same file
  const edited = "graph LR\n  X-->Y\n  Y-->Z\n";
  await ws.locator(".dg-src").fill(edited);
  await expect(ws.locator(".dg-preview svg")).toContainText("Z");
  expect(readFileSync(file, "utf8")).toBe(SRC);
  await ws.locator(".dg-save").click();
  await expect.poll(() => readFileSync(file, "utf8")).toBe(edited);

  // the library was fetched once for this page, however many diagrams it drew
  expect(libRequests).toHaveLength(1);

  // after a reload the diagram can be picked again, with the saved source
  libRequests.length = 0; // a new page loads the library again, once
  await open(page, "diagram");
  await expect(ws.locator(".dg-file")).toHaveValue(FILE);
  await expect(ws.locator(".dg-src")).toHaveValue(edited);

  // a second trigger for the same title makes a suffixed file; the first stays
  await page.locator('#views [data-view="sch"]').click();
  await page.locator("body").press("c");
  await panel.locator("[data-mm-open]").first().click();
  const second = join(root, "docs/diagrams/groesse-fuer-tests-2.mmd");
  await expect.poll(() => existsSync(second)).toBe(true);
  expect(readFileSync(second, "utf8")).toBe(SRC);
  expect(readFileSync(file, "utf8")).toBe(edited);
  await expect(ws.locator(".dg-file")).toHaveValue("docs/diagrams/groesse-fuer-tests-2.mmd");
  await expect(ws.locator(".dg-src")).toHaveValue(SRC);
  expect(libRequests).toHaveLength(1);
});

test("without a diagram the mermaid library is never requested", async ({ page }) => {
  const libRequests: string[] = [];
  page.on("request", (r) => {
    if (r.url().endsWith("/mermaid.min.js")) libRequests.push(r.url());
  });
  const root = await project(page);
  mkdirSync(join(root, ".netloom"), { recursive: true });
  writeFileSync(join(root, ".netloom", "chat.jsonl"), ""); // a chat without any diagram
  await open(page, "sch");
  say(root, "nodg", "just text");
  await page.locator("body").press("c");
  await expect(page.locator("#chat .ch-msg.them").last()).toContainText("just text");
  expect(libRequests).toEqual([]);
});

test("the split between source and preview can be dragged, stepped, reset and is restored", async ({ page }) => {
  await open(page, "sch");
  const root = await project(page);
  mkdirSync(join(root, "docs/diagrams"), { recursive: true });
  writeFileSync(join(root, "docs/diagrams/split.mmd"), "graph TD\n  A-->B\n");
  await open(page, "diagram", "docs/diagrams/split.mmd");
  const ws = page.locator('[data-ws="diagram"]');
  const handle = ws.locator(".dg-split");
  const src = ws.locator(".dg-src");
  const preview = ws.locator(".dg-preview");
  const width = async (l: import("@playwright/test").Locator) => (await l.boundingBox())!.width;
  await expect(preview.locator("svg")).toHaveCount(1);

  await expect(handle).toHaveAttribute("role", "separator");
  await expect(handle).toHaveAttribute("aria-orientation", "vertical");
  await expect(handle).toHaveAttribute("tabindex", "0");
  await expect(handle).toHaveCSS("cursor", "col-resize");
  const body = (await ws.locator(".dg-body").boundingBox())!;
  await expect(handle).toHaveAttribute("aria-valuenow", "50");
  expect(Math.abs((await width(src)) - (await width(preview)))).toBeLessThan(8);

  // drag: follows the pointer, both sides keep 200 px
  const hb = (await handle.boundingBox())!;
  const y = hb.y + hb.height / 2;
  await page.mouse.move(hb.x + 3, y);
  await page.mouse.down();
  await page.mouse.move(body.x + 400, y, { steps: 5 });
  expect(Math.abs((await width(src)) - 400)).toBeLessThan(3);
  await page.mouse.move(body.x + 20, y, { steps: 5 });
  expect(Math.abs((await width(src)) - 200)).toBeLessThan(3);
  await page.mouse.move(body.x + body.width - 20, y, { steps: 5 });
  expect(Math.abs((await width(preview)) - 200)).toBeLessThan(3);
  await page.mouse.move(body.x + 400, y, { steps: 5 });
  await page.mouse.up();
  expect(Number(await handle.getAttribute("aria-valuenow"))).toBeLessThan(50);
  // the svg still fits the preview
  expect((await preview.locator("svg").boundingBox())!.width).toBeLessThanOrEqual((await width(preview)) + 1);

  // keyboard
  await handle.focus();
  const before = await width(src);
  await page.keyboard.press("ArrowRight");
  expect(Math.abs((await width(src)) - before - 10)).toBeLessThan(2);
  await page.keyboard.press("Shift+ArrowLeft");
  expect(Math.abs((await width(src)) - before + 40)).toBeLessThan(2);
  expect(Number(await page.evaluate(() => localStorage.getItem("netloom.diagram.split")))).toBeGreaterThan(0);

  // restored after a reload
  const valuenow = await handle.getAttribute("aria-valuenow");
  const w = await width(src);
  await open(page, "diagram", "docs/diagrams/split.mmd");
  await expect(handle).toHaveAttribute("aria-valuenow", valuenow!);
  expect(Math.abs((await width(src)) - w)).toBeLessThan(3);

  // Home and double-click reset
  await handle.focus();
  await page.keyboard.press("Home");
  await expect(handle).toHaveAttribute("aria-valuenow", "50");
  await page.keyboard.press("ArrowRight");
  await handle.dblclick();
  await expect(handle).toHaveAttribute("aria-valuenow", "50");
  expect(Number(await page.evaluate(() => localStorage.getItem("netloom.diagram.split")))).toBeCloseTo(0.5, 2);
});

test("the narrow layout stacks source and preview and hides the handle", async ({ page }) => {
  await page.setViewportSize({ width: 700, height: 800 });
  await open(page, "sch");
  const root = await project(page);
  mkdirSync(join(root, "docs/diagrams"), { recursive: true });
  writeFileSync(join(root, "docs/diagrams/narrow.mmd"), "graph TD\n  A-->B\n");
  await open(page, "diagram", "docs/diagrams/narrow.mmd");
  const ws = page.locator('[data-ws="diagram"]');
  await expect(ws.locator(".dg-split")).toBeHidden();
  const s = (await ws.locator(".dg-src").boundingBox())!;
  const p = (await ws.locator(".dg-preview").boundingBox())!;
  expect(p.y).toBeGreaterThan(s.y);
  expect(Math.abs(s.width - p.width)).toBeLessThan(2);
});
