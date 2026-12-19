// Attachments in the composer, datasheet links that open the in-app viewer,
// and the schematic review panel. The test server has no LLM key, so the
// review runs its rule checks only and nothing is sent to a model.

import { createHash } from "node:crypto";
import { appendFileSync, existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { expect, open, test } from "./helpers";

/** A small valid PDF with one line of text per page (pdf.js really parses it). */
function makePdf(texts: string[]): Buffer {
  const objs: string[] = ["<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"];
  const pagesId = 2 + 2 * texts.length;
  const kids: number[] = [];
  for (const text of texts) {
    const stream = `BT /F1 12 Tf 72 720 Td (${text.replace(/[\\()]/g, "\\$&")}) Tj ET`;
    objs.push(`<< /Length ${stream.length} >>\nstream\n${stream}\nendstream`);
    objs.push(`<< /Type /Page /Parent ${pagesId} 0 R /MediaBox [0 0 612 792] /Contents ${objs.length} 0 R /Resources << /Font << /F1 1 0 R >> >> >>`);
    kids.push(objs.length);
  }
  objs.push(`<< /Type /Pages /Count ${kids.length} /Kids [${kids.map((k) => `${k} 0 R`).join(" ")}] >>`);
  objs.push(`<< /Type /Catalog /Pages ${pagesId} 0 R >>`);
  let out = "%PDF-1.4\n";
  const offsets = objs.map((body, i) => {
    const at = out.length;
    out += `${i + 1} 0 obj\n${body}\nendobj\n`;
    return at;
  });
  const xref = out.length;
  out += `xref\n0 ${objs.length + 1}\n0000000000 65535 f \n${offsets.map((o) => `${String(o).padStart(10, "0")} 00000 n \n`).join("")}`;
  out += `trailer\n<< /Size ${objs.length + 1} /Root ${objs.length} 0 R >>\nstartxref\n${xref}\n%%EOF\n`;
  return Buffer.from(out, "latin1");
}

const PNG = Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), Buffer.alloc(40)]);

test("attach files in the composer; chips before and after sending", async ({ page }) => {
  await open(page, "sch");
  await page.locator("body").press("c");
  const panel = page.locator("#chat");
  await panel.locator(".ch-file").setInputFiles([
    { name: "sketch.png", mimeType: "image/png", buffer: PNG },
    { name: "notes.txt", mimeType: "text/plain", buffer: Buffer.from("x") },
  ]);
  await expect(page.locator("#toast")).toContainText("only png, jpg and pdf");
  const pending = panel.locator("form .ch-file-chip");
  await expect(pending).toHaveCount(1);
  await expect(pending).toContainText("image: sketch-");
  // a second file, removed again before sending
  await panel.locator(".ch-file").setInputFiles([{ name: "second.png", mimeType: "image/png", buffer: PNG }]);
  await expect(pending).toHaveCount(2);
  await pending.nth(1).locator(".ch-x").click();
  await expect(pending).toHaveCount(1);
  const box = panel.locator(".ch-text");
  await box.fill("What does this sketch show?");
  await box.press("Enter");
  await expect(pending).toHaveCount(0);
  const sent = panel.locator(".ch-msg.me .ch-file-chip");
  await expect(sent).toHaveCount(1);
  await expect(sent).toHaveAttribute("href", /\/api\/v1\/chat\/attachment\?channel=main&name=sketch-/);
  const st = await (await page.request.get("/api/v1/chat?channel=main")).json();
  expect(st.rows.at(-1).attachments[0].type).toBe("image/png");
  // another thread does not show them
  await panel.locator(".ch-new").click();
  await expect(panel.locator(".ch-file-chip")).toHaveCount(0);
});

test("a datasheet link in a reply opens the viewer at that page", async ({ page }) => {
  await open(page, "sch");
  const root: string = (await (await page.request.get("/api/v1/project")).json()).path;
  const dir = join(root, ".netloom", "datasheets");
  mkdirSync(dir, { recursive: true });
  const pdf = makePdf(["NE555 precision timer", "pin functions", "Table 3 timing resistor"]);
  writeFileSync(join(dir, "NE555DR.pdf"), pdf);
  writeFileSync(join(dir, "NE555DR.pdf.pages.json"), JSON.stringify({
    sha256: createHash("sha256").update(pdf).digest("hex"),
    pages: ["NE555 precision timer", "pin functions", "Table 3 timing resistor"],
    outline: [{ title: "Timing", page: 3, level: 0 }],
  }));
  writeFileSync(join(dir, "index.json"), JSON.stringify({
    sheets: { "NE555DR.pdf": { name: "NE555DR.pdf", mpn: "NE555DR", lcsc: "C7593", facts: { manufacturer: "Texas Instruments", package: "SOIC-8" } } },
    by: { ne555dr: "NE555DR.pdf", c7593: "NE555DR.pdf" },
  }));
  mkdirSync(join(root, ".netloom", "chats"), { recursive: true });
  appendFileSync(join(root, ".netloom", "chat.jsonl"),
    JSON.stringify({ ts: "2026-01-01 10:00:00", id: "aaaa0001", role: "agent", text: "RA is at least 1 k, see [page 3, Table 3](datasheet:NE555DR#page=3).", channel: "main" }) + "\n");
  // pdf.js is a chunk of its own: not loaded until a datasheet is opened
  const chunks: string[] = [];
  page.on("request", (r) => { if (/datasheetPdf|pdf\.worker/.test(r.url())) chunks.push(r.url()); });
  await page.locator("#chat-btn").click();
  const link = page.locator("#chat .ds-link");
  await expect(link).toHaveText("page 3, Table 3");
  expect(chunks).toEqual([]);
  await link.click();
  const view = page.locator("#datasheet");
  await expect(view).toBeVisible();
  await expect(view.locator(".ds-title")).toHaveText("Datasheet: NE555DR");
  await expect(view.locator(".ds-page")).toHaveText("page 3 / 3");
  await expect(view.locator(".ds-facts")).toContainText("Texas Instruments");
  // pdf.js drew the pages from the app's own bundle: one view per page, page 3 on a canvas
  await expect(view.locator(".ds-pageview")).toHaveCount(3);
  const third = view.locator('.ds-pageview[data-pageview="3"] canvas');
  await expect(third).toBeVisible();
  expect(chunks.length).toBeGreaterThan(0);
  expect(chunks.every((u) => new URL(u).origin === new URL(page.url()).origin)).toBe(true);
  const fitWidth = await third.evaluate((c: HTMLCanvasElement) => c.width);
  // search lists the matching page; the outline jumps
  await view.locator(".ds-find input").fill("precision");
  await view.locator(".ds-find input").press("Enter");
  await expect(view.locator(".ds-count")).toHaveText("1 / 1");
  await expect(view.locator(".ds-page")).toHaveText("page 1 / 3");
  await view.locator(".ds-find input").fill("nowhere in here");
  await view.locator(".ds-find input").press("Enter");
  await expect(view.locator(".ds-count")).toHaveText("no matches");
  await view.locator(".ds-outline .ds-jump").click();
  await expect(view.locator(".ds-page")).toHaveText("page 3 / 3");
  await view.locator('[data-ds="in"]').click();
  await expect(view.locator(".ds-zoom")).toHaveText("125%");
  // zooming draws the page again at the new size (no stretched bitmap)
  const ratio = await page.evaluate(() => devicePixelRatio);
  const want = 612 * 1.25 * (96 / 72) * ratio; // 125 % of a letter page, in device pixels
  await expect.poll(() => third.evaluate((c: HTMLCanvasElement) => c.width)).toBeGreaterThan(want - 3);
  expect(await third.evaluate((c: HTMLCanvasElement) => c.width)).toBeLessThan(want + 3);
  expect(Math.round(await third.evaluate((c: HTMLCanvasElement) => c.width / parseFloat(c.style.width)))).toBe(ratio);
  expect(fitWidth).toBeGreaterThan(0);
  await view.locator('[data-ds="close"]').click();
  await expect(view).toBeHidden();
  // an unknown part says why instead of showing an empty pane
  await page.route("**/api/v1/parts/datasheet?*", (r) => r.fulfill({ status: 404, json: { ok: false, reason: "LM999 has no datasheet link in the catalogue" } }));
  await page.evaluate(() => document.querySelector<HTMLElement>("#chat .ds-link")!.setAttribute("data-datasheet", "LM999"));
  await link.click();
  await expect(view.locator(".ds-msg.err")).toContainText("This datasheet can't be shown in Netloom");
  await expect(view.locator(".ds-orig")).toHaveCount(0); // no known address, no link
  await expect(view.locator(".ds-tab")).toHaveCount(2);
  expect(new URL(page.url()).pathname).toBe("/");
});

test("datasheets open in tabs that keep their state, and come back after a reload", async ({ page }) => {
  await open(page, "sch");
  const root: string = (await (await page.request.get("/api/v1/project")).json()).path;
  const dir = join(root, ".netloom", "datasheets");
  mkdirSync(dir, { recursive: true });
  const sheets: Record<string, string[]> = { NE555DR: ["NE555 precision timer", "pin functions", "Table 3 timing resistor"], LM317: ["LM317 regulator", "dropout voltage"] };
  const index: { sheets: Record<string, unknown>; by: Record<string, string> } = { sheets: {}, by: {} };
  for (const [mpn, pages] of Object.entries(sheets)) {
    const pdf = makePdf(pages);
    writeFileSync(join(dir, `${mpn}.pdf`), pdf);
    writeFileSync(join(dir, `${mpn}.pdf.pages.json`), JSON.stringify({ sha256: createHash("sha256").update(pdf).digest("hex"), pages, outline: [] }));
    index.sheets[`${mpn}.pdf`] = { name: `${mpn}.pdf`, mpn, lcsc: "", facts: { datasheet: `https://example.com/${mpn}.pdf` } };
    index.by[mpn.toLowerCase()] = `${mpn}.pdf`;
  }
  writeFileSync(join(dir, "index.json"), JSON.stringify(index));
  await page.reload();
  await page.waitForSelector("#project");
  const view = page.locator("#datasheet");
  const show = (part: string, p = 1, opts: object = {}) =>
    page.evaluate(([a, b, c]) => (window as unknown as { __netloom: { openDatasheet(part: string, page: number, o: object): void } }).__netloom.openDatasheet(a as string, b as number, c as object), [part, p, opts]);
  await show("NE555DR", 3, { url: "https://example.com/original.pdf" });
  const tabs = view.locator(".ds-tab");
  await expect(tabs).toHaveCount(1);
  await expect(view.locator(".ds-page")).toHaveText("page 3 / 3");
  const orig = view.locator(".ds-orig");
  await expect(orig).toHaveAttribute("href", "https://example.com/original.pdf");
  await expect(orig).toHaveAttribute("target", "_blank");
  await expect(orig).toHaveAttribute("rel", "noopener noreferrer");
  await view.locator(".ds-find input").fill("precision");
  await view.locator(".ds-find input").press("Enter");
  await expect(view.locator(".ds-count")).toHaveText("1 / 1");
  await view.locator('[data-ds="in"]').click();
  // a second part: a second tab; its link comes from the datasheet's own source
  await show("LM317", 1);
  await expect(tabs).toHaveCount(2);
  await expect(view.locator(".ds-tabbtn")).toHaveText(["NE555DR", "LM317"]);
  await expect(view.locator(".ds-page")).toHaveText("page 1 / 2");
  await expect(view.locator(".ds-orig")).toHaveAttribute("href", "https://example.com/LM317.pdf");
  await expect(view.locator(".ds-count")).toHaveText("");
  // back: page, zoom and matches of the first tab are there again
  await view.locator('[data-tab="NE555DR"]').click();
  await expect(view.locator(".ds-page")).toHaveText("page 1 / 3");
  await expect(view.locator(".ds-zoom")).toHaveText("125%");
  await expect(view.locator(".ds-find input")).toHaveValue("precision");
  await expect(view.locator(".ds-count")).toHaveText("1 / 1");
  // opening an open part focuses it at the requested page and adds no tab
  await show("LM317", 2);
  await expect(tabs).toHaveCount(2);
  await expect(view.locator(".ds-page")).toHaveText("page 2 / 2");
  // the tabs survive a reload of the project
  await page.reload();
  await expect(tabs).toHaveCount(2);
  await expect(view.locator(".ds-tab.on")).toContainText("LM317");
  await expect(view.locator(".ds-page")).toHaveText("page 2 / 2");
  // × closes only its tab; closing the last one hides the viewer
  await view.locator('[data-tabx="LM317"]').click();
  await expect(tabs).toHaveCount(1);
  await expect(view.locator(".ds-tab.on")).toContainText("NE555DR");
  await view.locator('[data-tabx="NE555DR"]').click();
  await expect(view).toBeHidden();
});

test("the review panel sits beside the ERC results; dismiss survives a re-run", async ({ page }) => {
  await open(page, "sch");
  const root: string = (await (await page.request.get("/api/v1/project")).json()).path;
  // the sample schematic is clean: answer the review with two findings, with the
  // dismissed flags the real server stored (.netloom/review.json)
  const findings = [
    { id: "", check: "decoupling", source: "check", ref: "R1", severity: "error", text: "R1 <needs> a look", fix_prompt: "Fix R1", datasheet_checked: false, items: [], net: null },
    { id: "", check: "pullup", source: "check", ref: "D1", severity: "warning", text: "D1 could be brighter", fix_prompt: "Fix D1", datasheet_checked: false, items: [], net: null },
  ];
  await page.route("**/api/v1/sch/review", async (route) => {
    let gone: Record<string, { text: string }> = {};
    try {
      gone = JSON.parse(readFileSync(join(root, ".netloom", "review.json"), "utf8")).dismissed;
    } catch { /* nothing dismissed yet */ }
    const texts = new Set(Object.values(gone).map((g) => g.text));
    const list = findings.map((f, i) => ({ ...f, id: `f${i}`, dismissed: texts.has(f.text) }));
    await route.fulfill({ json: { ok: true, file: "rc_led.kicad_sch", findings: list, errors: [{ ref: "U9", reason: "the answer is not JSON" }], llm: "skipped", dismissed: list.filter((f) => f.dismissed).length } });
  });
  const ws = page.locator('[data-ws="sch"]');
  await ws.locator('[data-act="erc"]').click();
  await ws.locator('[data-act="review"]').click();
  const panel = page.locator("#bottom .review");
  await expect(panel.locator(".ck-head")).toContainText("Review 2 findings");
  await expect(page.locator('#bottom .checks[data-for="sch"]')).toBeVisible(); // ERC stays beside it, in the same tab
  await expect(panel).toContainText("Rule checks only");
  await expect(panel.locator(".rv-errors")).toContainText("U9: the answer is not JSON");
  await expect(panel.locator(".rv-ref")).toHaveText(["D1", "R1"]);
  await expect(panel).toContainText("R1 <needs> a look");
  const rows = panel.locator(".rv-row");
  await rows.first().locator('[data-review="dismiss"]').click();
  await expect(rows).toHaveCount(1);
  await expect(panel.locator(".rv-hidden")).toContainText("1 dismissed");
  await expect.poll(() => existsSync(join(root, ".netloom", "review.json"))).toBe(true);
  await ws.locator('[data-act="review"]').click();
  await expect(panel.locator(".rv-hidden")).toContainText("1 dismissed");
  await expect(rows).toHaveCount(1);
  await panel.locator('[data-review="toggle"]').click();
  await panel.locator('[data-review="restore"]').click();
  await expect(panel.locator(".rv-hidden")).toHaveCount(0);
  await expect(rows).toHaveCount(2);
  // Fix without a key: the hint, not a silent failure
  await rows.first().locator('[data-review="fix"]').click();
  await expect(page.locator("#toast")).toContainText("needs a key");
});
