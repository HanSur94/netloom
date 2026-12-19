// Parts drawer preview: KiCad library symbols drawn in the app, and
// JLCPCB / LCSC parts with photos, symbol + footprint drawings, attributes,
// prices and stock. Shop answers are canned (no internet in the test).

import { readFileSync } from "node:fs";
import type { Page, Route } from "@playwright/test";
import { expect, open, test } from "./helpers";

const ROW = {
  source: "jlcpcb", lcsc: "C7593", mpn: "NE555DR", manufacturer: "Texas Instruments", desc: "SOIC-8 555 timer",
  package: "SOIC-8", category: "555 Timers", library_type: "expand", preferred: true, stock: 173754, price: 0.1081,
  prices: [{ qty: 1, usd: 0.1081 }], datasheet: "https://example.invalid/ds.pdf", url: "https://example.invalid/p",
  attributes: [], importable: true,
};
const DETAIL = {
  ok: true, lcsc: "C7593", source: "lcsc", mpn: "NE555DR", manufacturer: "TI", title: "Precision Timers",
  desc: "SOIC-8 Programmable Timers and Oscillators RoHS", category: "Timers", package: "SOIC-8",
  images: ["/e2e-photo-1.png", "/e2e-photo-2.png"],
  symbol_svg: "https://image.easyeda.com/s.svg", footprint_svg: "https://image.easyeda.com/p.svg",
  datasheet: "https://example.invalid/ds.pdf", url: "https://www.lcsc.com/product-detail/C7593.html",
  stock: 127035, prices: [{ qty: 5, usd: 0.109 }, { qty: 50, usd: 0.0848 }],
  attributes: [{ name: "Supply Current", value: "2mA" }, { name: "Operating Temperature", value: "0℃~+70℃" }],
  rohs: true, min_order: 5, library_type: "expand", preferred: true, jlc_stock: 173754,
  jlc_prices: [{ qty: 1, usd: 0.1081 }, { qty: 50, usd: 0.0842 }],
};
const PNG = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==", "base64");
const SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect x="1" y="1" width="8" height="8" fill="none" stroke="red"/></svg>';

test("KiCad library parts preview their real symbol", async ({ page }) => {
  await open(page, "sch");
  await page.locator("#parts-btn").click();
  const drawer = page.locator("#parts");
  await drawer.locator('[data-src="kicad"]').click();
  await drawer.locator(".pd-search input").fill("LM358");
  await drawer.locator(".pd-search button").click();
  const preview = drawer.locator(".pd-preview");
  await expect(preview.locator("h3")).toHaveText("LM358");
  await expect(preview.locator(".pv-svg svg polyline").first()).toBeAttached(); // the op-amp triangle
  await expect(preview.locator(".pv-svg svg text", { hasText: "LM358" })).toHaveCount(1);
  await expect(drawer.locator(".pd-row.sel")).toHaveCount(1);
  // ↓ walks the results and the preview follows
  const rows = await drawer.locator(".pd-row").count();
  if (rows > 1) {
    await drawer.locator(".pd-row.sel").focus();
    await page.keyboard.press("ArrowDown");
    await expect(drawer.locator('.pd-row[data-row="1"]')).toHaveClass(/sel/);
  }
  await preview.locator("[data-add]").click();
  await expect(drawer).toBeHidden();
  await expect(page.locator("#st-hint")).toContainText("click to place");
  await page.locator("body").press("Escape");
});

test("JLCPCB parts preview photos, symbol, footprint, attributes and prices", async ({ page }) => {
  let svgCalls = 0;
  await page.route("**/api/v1/parts/search?*", (r) => r.fulfill({ json: { ok: true, total: 1, results: [ROW] } }));
  await page.route("**/api/v1/parts/detail?*", (r) => r.fulfill({ json: DETAIL }));
  await page.route("**/api/v1/parts/svg?*", (r) => {
    svgCalls++;
    return r.fulfill({ body: SVG, contentType: "image/svg+xml" });
  });
  await page.route("**/e2e-photo-*.png", (r) => r.fulfill({ body: PNG, contentType: "image/png" }));
  await open(page, "sch");
  await page.locator("#parts-btn").click();
  const drawer = page.locator("#parts");
  await drawer.locator(".pd-search input").fill("NE555");
  await drawer.locator(".pd-search input").press("Enter");
  const preview = drawer.locator(".pd-preview");
  await expect(preview.locator("h3")).toHaveText("NE555DR");
  await expect(preview).toContainText("Extended, preferred");
  await expect(preview.locator(".pv-photo")).toHaveAttribute("src", "/e2e-photo-1.png");
  await preview.locator('[data-photo="/e2e-photo-2.png"]').click();
  await expect(preview.locator(".pv-photo")).toHaveAttribute("src", "/e2e-photo-2.png");
  // EasyEDA drawings go through the viewer, as real images
  const sym = preview.locator('img[alt="Schematic symbol"]');
  await expect(sym).toHaveAttribute("src", /\/api\/v1\/parts\/svg\?lcsc=C7593&kind=symbol/);
  await expect.poll(() => sym.evaluate((i: HTMLImageElement) => i.naturalWidth)).toBeGreaterThan(0);
  await expect(preview.locator('img[alt="Footprint"]')).toHaveAttribute("src", /kind=footprint/);
  expect(svgCalls).toBe(2);
  await expect(preview).toContainText("Supply Current");
  await expect(preview).toContainText("LCSC 127,035, JLCPCB 173,754");
  await expect(preview.locator("table").first()).toContainText("$0.0842");
  // the datasheet opens inside the app (the server fetches and caches it), not in a new tab
  await expect(preview.locator('button:has-text("Datasheet")')).toHaveAttribute("data-datasheet", "C7593");
  await expect(preview.locator("[data-add]")).toHaveText("Import & add");
});

test("filter chips narrow the search and the price shows its ladder", async ({ page }) => {
  const asked: string[] = [];
  await page.route("**/api/v1/parts/search?*", (r) => {
    const url = new URL(r.request().url());
    asked.push(url.search);
    const stock = url.searchParams.get("min_stock");
    const bare = { ...ROW, lcsc: "C9999", mpn: "NE555P", prices: undefined };
    return r.fulfill({ json: { ok: true, total: 1, results: stock ? [bare] : [ROW, bare] } });
  });
  await page.route("**/api/v1/parts/detail?*", (r) => r.fulfill({ json: DETAIL }));
  await page.route("**/api/v1/parts/svg?*", (r) => r.fulfill({ body: SVG, contentType: "image/svg+xml" }));
  await page.route("**/e2e-photo-*.png", (r) => r.fulfill({ body: PNG, contentType: "image/png" }));
  await open(page, "sch");
  await page.locator("#parts-btn").click();
  const drawer = page.locator("#parts");
  await drawer.locator(".pd-search input").fill("NE555");
  await drawer.locator(".pd-search input").press("Enter");
  await expect(drawer.locator(".pd-row")).toHaveCount(2);
  // the row's own price breaks are the tooltip
  await expect(drawer.locator(".pd-row").first().locator(".pd-price")).toHaveAttribute("title", "1+  $0.1081");
  // a chip searches again with its filter
  const stock = drawer.getByRole("button", { name: "In stock" });
  await stock.click();
  await expect(stock).toHaveAttribute("aria-pressed", "true");
  await expect(drawer.locator(".pd-row")).toHaveCount(1);
  expect(asked.at(-1)).toContain("min_stock=1");
  await drawer.getByRole("button", { name: "Basic only" }).click();
  await drawer.getByLabel("Package contains").fill("SOIC-8");
  await drawer.getByLabel("Package contains").press("Enter");
  await expect.poll(() => asked.at(-1)).toContain("package=SOIC-8");
  expect(asked.at(-1)).toContain("basic_only=1");
  // a row without price breaks gets the ladder from the detail call on hover
  const price = drawer.locator(".pd-row .pd-price");
  await price.hover();
  await expect(price).toHaveAttribute("title", "5+  $0.1090\n50+  $0.0848");
  // KiCad library symbols have no stock: the filters go away
  await drawer.locator('[data-src="kicad"]').click();
  await expect(drawer.locator(".pd-filters")).toBeHidden();
});

test("the Category select narrows the list, the count and the request", async ({ page }) => {
  const asked: string[] = [];
  const mk = (n: number, category: string) =>
    Array.from({ length: n }, (_, i) => ({ ...ROW, package: i < 2 ? "SOT-223" : "SOIC-8", lcsc: `C${category.length}${i}`, mpn: `${category.replace(/ /g, "")}${i}`, category, prices: undefined }));
  const all = [...mk(3, "Low Drop Out"), ...mk(2, "Linear Voltage Regulators"), ...mk(1, "Power Management ICs")];
  await page.route("**/api/v1/parts/search?*", (r) => {
    const url = new URL(r.request().url());
    asked.push(url.search);
    // the server ignores the category on purpose, but applies the package filter
    const pkg = url.searchParams.get("package");
    const hits = pkg ? all.filter((p) => p.package === pkg) : all;
    return r.fulfill({ json: { ok: true, total: hits.length, results: url.searchParams.get("source") === "kicad" ? [] : hits } });
  });
  await page.route("**/api/v1/parts/detail?*", (r) => r.fulfill({ json: DETAIL }));
  await page.route("**/api/v1/parts/svg?*", (r) => r.fulfill({ body: SVG, contentType: "image/svg+xml" }));
  await page.route("**/e2e-photo-*.png", (r) => r.fulfill({ body: PNG, contentType: "image/png" }));
  await open(page, "sch");
  await page.locator("#parts-btn").click();
  const drawer = page.locator("#parts");
  const cat = drawer.getByLabel("Category");
  await expect(cat).toBeHidden();
  await drawer.locator(".pd-search input").fill("LDO");
  await drawer.locator(".pd-search input").press("Enter");
  await expect(drawer.locator(".pd-row")).toHaveCount(6);
  await expect(drawer.locator(".pd-count")).toHaveText("6 results");
  await expect(cat.locator("option")).toHaveText(["All categories", "Low Drop Out (3)", "Linear Voltage Regulators (2)", "Power Management ICs (1)"]);
  await expect(cat).toHaveValue("");
  await cat.selectOption("Low Drop Out");
  await expect(drawer.locator(".pd-row")).toHaveCount(3);
  await expect(drawer.locator(".pd-row:not([data-category='Low Drop Out'])")).toHaveCount(0);
  await expect(drawer.locator(".pd-count")).toHaveText("3 results");
  await expect.poll(() => asked.at(-1)).toContain("category=Low%20Drop%20Out");
  await expect(drawer.locator(".pd-row")).toHaveCount(3); // still narrowed once the unfiltered answer lands
  await expect(cat.locator("option")).toHaveCount(4);
  // another filter resets the category and rebuilds the options from the new results
  await drawer.locator('[data-filter="package"]').fill("SOT-223");
  await drawer.locator('[data-filter="package"]').press("Enter");
  await expect.poll(() => asked.at(-1)).toContain("package=SOT-223");
  expect(asked.at(-1)).not.toContain("category");
  await expect(cat).toHaveValue("");
  await expect(drawer.locator(".pd-row")).toHaveCount(5);
  await expect(drawer.locator(".pd-count")).toHaveText("5 results");
  await expect(cat.locator("option")).toHaveText(["All categories", "Linear Voltage Regulators (2)", "Low Drop Out (2)", "Power Management ICs (1)"]);
  await cat.selectOption("Low Drop Out");
  await expect(drawer.locator(".pd-row")).toHaveCount(2);
  await expect(drawer.locator(".pd-count")).toHaveText("2 results");
  await drawer.locator('[data-filter="basic"]').click();
  await expect.poll(() => asked.at(-1)).toContain("basic_only=1");
  expect(asked.at(-1)).not.toContain("category");
  await expect(cat).toHaveValue("");
  await drawer.locator('[data-filter="basic"]').click();
  await drawer.locator('[data-filter="package"]').fill("");
  await drawer.locator('[data-filter="package"]').press("Enter");
  await expect(cat.locator("option")).toHaveText(["All categories", "Low Drop Out (3)", "Linear Voltage Regulators (2)", "Power Management ICs (1)"]);
  await cat.selectOption("Low Drop Out");
  await expect(drawer.locator(".pd-row")).toHaveCount(3);
  await cat.selectOption("");
  await expect(drawer.locator(".pd-row")).toHaveCount(6);
  await expect(drawer.locator(".pd-count")).toHaveText("6 results");
  await expect.poll(() => asked.at(-1)).not.toContain("category");
  await drawer.locator('[data-src="kicad"]').click();
  await expect(cat).toBeHidden();
  await expect.poll(() => asked.at(-1)).toContain("source=kicad");
  expect(asked.at(-1)).not.toContain("category");
});

test("the Parts drawer's datasheets open in the app, never in a browser page", async ({ page, context }) => {
  const ds: string[] = [];
  await page.route("**/api/v1/parts/search?*", (r) => r.fulfill({ json: { ok: true, total: 1, results: [{ ...ROW, lcsc: undefined, source: "digikey", digikey: "NE555DR-ND" }] } }));
  await page.route("**/api/v1/parts/datasheet?*", (r) => { ds.push(r.request().url()); return r.fulfill({ status: 404, json: { ok: false, reason: "no PDF" } }); });
  let popups = 0;
  page.on("popup", () => popups++);
  context.on("page", () => popups++);
  await open(page, "sch");
  await page.locator("#parts-btn").click();
  const drawer = page.locator("#parts");
  await drawer.locator(".pd-search input").fill("NE555");
  await drawer.locator(".pd-search input").press("Enter");
  const row = drawer.locator(".pd-row");
  await expect(row).toHaveCount(1);
  await expect(drawer.locator('.pd-row a[target="_blank"][href*="ds.pdf"]')).toHaveCount(0);
  await row.locator("button.link", { hasText: "datasheet" }).click();
  const view = page.locator("#datasheet");
  await expect(view).toBeVisible();
  await expect(view.locator(".ds-msg.err")).toContainText("This datasheet can't be shown in Netloom");
  await expect(view.getByText("Open original")).toBeVisible();
  await view.locator('[data-ds="close"]').click(); // the viewer covers the stage; back to the drawer
  // the preview's Datasheet action does the same
  await row.click();
  await expect(drawer.locator(".pd-preview h3")).toHaveText("NE555DR");
  await drawer.locator('.pd-preview button:has-text("Datasheet")').click();
  await expect(view).toBeVisible();
  expect(popups).toBe(0);
  expect(ds.length).toBeGreaterThan(0);
});

// ---- Symbol / Footprint / 3D views of the preview ------------------------- //

const WRL = readFileSync(new URL("../../tests/fixtures/parts/box.wrl", import.meta.url), "utf8");
const KROW = (name: string, footprint: string) => ({ source: "kicad", name, lib_id: `${name === "LM358" ? "Amplifier_Operational" : "Regulator_Linear"}:${name}`, desc: name, footprint, datasheet: "~", keywords: "" });
const FOOTPRINT = {
  uuid: "u", ref: "", value: "", lib: "Regulator_Linear:AMS1117-3.3", props: {}, at: [0, 0], rot: 0, side: "F", locked: false, attrs: [],
  bbox: [-3, -2, 3, 2], courtyard: null, graphics: [], texts: [],
  pads: [{ number: "1", type: "smd", at: [-2, 0], size: [1, 1], layers: ["F.Cu"], polys: [[[-2.5, -0.5], [-1.5, -0.5], [-1.5, 0.5], [-2.5, 0.5]]], circle: null, drill: null }],
};

async function lcscDrawer(page: Page, model: (r: Route) => unknown) {
  await page.route("**/api/v1/parts/search?*", (r) => r.fulfill({ json: { ok: true, total: 2, results: [ROW, { ...ROW, lcsc: "C9999", mpn: "NE555P" }] } }));
  await page.route("**/api/v1/parts/detail?*", (r) => r.fulfill({ json: { ...DETAIL, lcsc: new URL(r.request().url()).searchParams.get("lcsc"), mpn: new URL(r.request().url()).searchParams.get("lcsc") === "C9999" ? "NE555P" : "NE555DR" } }));
  await page.route("**/api/v1/parts/svg?*", (r) => r.fulfill({ body: SVG, contentType: "image/svg+xml" }));
  await page.route("**/e2e-photo-*.png", (r) => r.fulfill({ body: PNG, contentType: "image/png" }));
  await page.route("**/api/v1/parts/model?*", (r) => model(r));
  await open(page, "sch");
  await page.locator("#parts-btn").click();
  const drawer = page.locator("#parts");
  await drawer.locator(".pd-search input").fill("NE555");
  await drawer.locator(".pd-search input").press("Enter");
  await expect(drawer.locator(".pd-preview h3")).toHaveText("NE555DR");
  return drawer;
}

test("an LCSC preview switches between Symbol, Footprint and a 3D model fetched on demand", async ({ page }) => {
  const asked: string[] = [];
  const drawer = await lcscDrawer(page, (r) => { asked.push(r.request().url()); return r.fulfill({ body: WRL, contentType: "model/vrml" }); });
  const preview = drawer.locator(".pd-preview");
  await expect(preview.locator('[role="tablist"] [role="tab"]')).toHaveText(["Symbol", "Footprint", "3D"]);
  await expect(preview.locator('[data-view="symbol"]')).toHaveAttribute("aria-selected", "true");
  expect(await preview.locator(".pv-box").evaluate((b) => b.getBoundingClientRect().height)).toBe(220);
  expect(asked).toEqual([]); // nothing is fetched before the 3D view opens
  await preview.locator('[data-view="footprint"]').click();
  await expect(preview.locator('img[alt="Footprint"]')).toBeVisible();
  await expect(preview.locator(".pv-cap-t")).toHaveText("Footprint (EasyEDA)");
  await preview.locator('[data-view="3d"]').click();
  await expect(preview.locator(".pv-3d")).toHaveAttribute("data-model3d", "loaded");
  expect(asked).toHaveLength(1);
  expect(asked[0]).toContain("/api/v1/parts/model?lcsc=C7593");
  await expect(preview.locator(".pv-3d canvas")).toHaveCount(1);
  await expect(preview.locator(".pv-hint")).toBeVisible();
  await expect(preview.locator(".pv-state")).toHaveCount(0);
  // Home on the switch goes back to Symbol and disposes the viewer
  await preview.locator('[data-view="3d"]').press("Home");
  await expect(preview.locator('[data-view="symbol"]')).toHaveAttribute("aria-selected", "true");
  await expect(preview.locator("canvas")).toHaveCount(0);
});

test("a part without a 3D model says so and shows no error", async ({ page }) => {
  const drawer = await lcscDrawer(page, (r) => r.fulfill({ status: 404, json: { ok: false, reason: "no model" } }));
  const preview = drawer.locator(".pd-preview");
  await preview.locator('[data-view="3d"]').click();
  await expect(preview.locator(".pv-state")).toHaveText("No 3D model");
  await expect(preview.locator(".err, .pv-state.bad")).toHaveCount(0);
  await expect(preview.locator("canvas")).toHaveCount(0);
});

test("only one 3D viewer lives while stepping through results, none after close", async ({ page }) => {
  const drawer = await lcscDrawer(page, (r) => r.fulfill({ body: WRL, contentType: "model/vrml" }));
  const preview = drawer.locator(".pd-preview");
  await preview.locator('[data-view="3d"]').click();
  await expect(preview.locator(".pv-3d")).toHaveAttribute("data-model3d", "loaded");
  await drawer.locator(".pd-row.sel").focus();
  await page.keyboard.press("ArrowDown");
  await expect(preview.locator("h3")).toHaveText("NE555P");
  await expect(preview.locator('[data-view="3d"]')).toHaveAttribute("aria-selected", "true"); // the view stays
  await expect(preview.locator(".pv-3d")).toHaveAttribute("data-model3d", "loaded");
  await expect(preview.locator("canvas")).toHaveCount(1);
  await drawer.locator('.pd-row[data-row="0"]').click();
  await expect(preview.locator("h3")).toHaveText("NE555DR");
  await expect(preview.locator(".pv-3d")).toHaveAttribute("data-model3d", "loaded");
  await expect(drawer.locator("canvas")).toHaveCount(1);
  await drawer.locator("[data-close]").click();
  await expect(drawer.locator("canvas")).toHaveCount(0);
  // reopened, the first preview starts on Symbol again
  await page.locator("#parts-btn").click();
  await expect(preview.locator('[data-view="symbol"]')).toHaveAttribute("aria-selected", "true");
  await expect(preview.locator('[data-view="3d"]')).toHaveAttribute("aria-selected", "false");
  await expect(preview.locator(".pv-box")).toHaveAttribute("data-shown", "symbol");
});

test("a model that answers after the user moved on is not drawn into the new preview", async ({ page }) => {
  let release: () => void = () => undefined;
  const gate = new Promise<void>((res) => (release = res));
  const drawer = await lcscDrawer(page, async (r) => {
    if (r.request().url().includes("C7593")) {
      await gate; // the first part's model is slow, and when it comes it is a real one
      return r.fulfill({ body: WRL, contentType: "model/vrml" });
    }
    return r.fulfill({ status: 404, json: { ok: false } });
  });
  const preview = drawer.locator(".pd-preview");
  await preview.locator('[data-view="3d"]').click();
  await expect(preview.locator(".pv-state")).toHaveText("Loading 3D model…");
  await drawer.locator(".pd-row.sel").focus();
  await page.keyboard.press("ArrowDown");
  await expect(preview.locator("h3")).toHaveText("NE555P");
  await expect(preview.locator(".pv-state")).toHaveText("No 3D model");
  release();
  await page.waitForTimeout(300);
  await expect(preview.locator("h3")).toHaveText("NE555P");
  await expect(preview.locator(".pv-state")).toHaveText("No 3D model");
  await expect(preview.locator("canvas")).toHaveCount(0);
});

test("KiCad parts draw the footprint of their Footprint field and have none without one", async ({ page }) => {
  const asked: string[] = [];
  await page.route("**/api/v1/parts/search?*", (r) => r.fulfill({ json: { ok: true, total: 2, results: [KROW("AMS1117-3.3", "Regulator_Linear:AMS1117-3.3"), KROW("LM358", "")] } }));
  // canned symbol: the test must not depend on KiCad libraries being installed
  await page.route("**/api/v1/lib/symbol?*", (r) => r.fulfill({ json: { ok: true, symbol: { bbox: [-3, -3, 3, 3], graphics: [{ t: "poly", pts: [[-2, -2], [2, 0], [-2, 2], [-2, -2]], w: 0.254, fill: "none" }], pins: [], pin_texts: [], fields: [], units: 1, value: "X" } } }));
  await page.route("**/api/v1/fp/footprint?*", (r) => { asked.push(r.request().url()); return r.fulfill({ json: { ok: true, footprint: FOOTPRINT } }); });
  await page.route("**/api/v1/parts/model?*", (r) => { asked.push(r.request().url()); return r.fulfill({ body: WRL, contentType: "model/vrml" }); });
  await open(page, "sch");
  await page.locator("#parts-btn").click();
  const drawer = page.locator("#parts");
  await drawer.locator('[data-src="kicad"]').click();
  await drawer.locator(".pd-search input").fill("AMS1117");
  await drawer.locator(".pd-search input").press("Enter");
  const preview = drawer.locator(".pd-preview");
  await expect(preview.locator("h3")).toHaveText("AMS1117-3.3");
  await expect(preview.locator(".pv-svg svg")).toBeAttached();
  expect(asked).toEqual([]);
  await preview.locator('[data-view="footprint"]').click();
  await expect(preview.locator('.pv-pane[data-pane="footprint"] svg polygon').first()).toBeAttached();
  await expect(preview.locator(".pv-cap-t")).toHaveText("Regulator_Linear:AMS1117-3.3");
  expect(asked).toHaveLength(1);
  expect(asked[0]).toContain("/api/v1/fp/footprint?id=Regulator_Linear%3AAMS1117-3.3");
  // the next part has no footprint: states, and no request for it
  await drawer.locator(".pd-row.sel").focus();
  await page.keyboard.press("ArrowDown");
  await expect(preview.locator("h3")).toHaveText("LM358");
  await expect(preview.locator('.pv-pane[data-pane="footprint"] .pv-state')).toHaveText("No footprint assigned");
  await preview.locator('[data-view="3d"]').click();
  await expect(preview.locator('.pv-pane[data-pane="3d"] .pv-state')).toHaveText("No 3D model");
  expect(asked).toHaveLength(1);
});
