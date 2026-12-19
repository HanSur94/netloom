// "Import schematic PDF…" in the App menu: the page picker for a multi-page PDF,
// the hand-over to the agent's rebuild-pdf skill, and how the rebuild thread reads.
// The chat API is mocked: no agent runs here.

import { join } from "node:path";
import { expect, open, test } from "./helpers";
import type { Page } from "@playwright/test";

/** A valid PDF with one page per entry; "" makes a page with no text layer (a scan). */
function pdfOf(texts: string[]): Buffer {
  const objs: string[] = ["<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"];
  const pagesId = 2 + 2 * texts.length;
  const kids: number[] = [];
  for (const text of texts) {
    const stream = text ? `BT /F1 12 Tf 72 720 Td (${text}) Tj ET` : "0.5 g 100 100 200 200 re f";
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

const DIVIDER = join(process.cwd(), "..", "tools", "pdf-spike", "divider-power.pdf");

/** The chat API with an agent set up, attach and send mocked; `state` may rewrite the thread. */
async function mockRebuildChat(page: Page, state: (body: any) => void = () => {}) {
  const seen = { attach: [] as any[], send: [] as any[] };
  await page.route("**/api/v1/chat?channel=*", async (route) => {
    try {
      const res = await route.fetch();
      const body = await res.json();
      body.modes = { ...body.modes, agent: true, agent_model: "test-model", backend: "agent" };
      state(body);
      await route.fulfill({ response: res, json: body });
    } catch {
      // a request still on its way when the test ends
    }
  });
  await page.route("**/api/v1/chat/attach", async (route) => {
    const b = route.request().postDataJSON();
    seen.attach.push(b);
    await route.fulfill({ json: { ok: true, attachment: { name: b.name, type: "application/pdf", size: 1000 } } });
  });
  await page.route("**/api/v1/chat/send", async (route) => {
    seen.send.push(route.request().postDataJSON());
    await route.fulfill({ json: { ok: true, id: "abcd1234", channel: "main", mode: "agent" } });
  });
  return seen;
}

const menuEntry = (page: Page) => page.locator('#menu [role="menuitem"]', { hasText: "Import schematic PDF…" });
const pickPdf = async (page: Page, name: string, buffer: Buffer) => {
  await page.locator("#menu-btn").click();
  const chooser = page.waitForEvent("filechooser");
  await menuEntry(page).click();
  await (await chooser).setFiles({ name, mimeType: "application/pdf", buffer });
};

test("Import schematic PDF… sits below the EDA import; without a project it is disabled with its reason", async ({ page }) => {
  await page.route("**/api/v1/project", async (route) => {
    const res = await route.fetch();
    await route.fulfill({ response: res, json: { ...(await res.json()), files: [] } });
  });
  await page.goto("/");
  await expect(page.locator("#live")).toContainText("live");
  await page.locator("#menu-btn").click();
  const labels = await page.locator('#menu [role="menuitem"] > span:first-child').allTextContents();
  const at = labels.indexOf("Import from EAGLE, Altium or EasyEDA");
  expect(at).toBeGreaterThan(-1);
  expect(labels[at + 1]).toBe("Import schematic PDF…");
  expect(labels[at + 2]).toBe("Recover unsaved work");
  const entry = menuEntry(page);
  await expect(entry).toBeDisabled();
  await expect(entry).toHaveAttribute("title", "Open a project first");
  await expect(entry.locator(".why")).toHaveText("Open a project first");
});

test("a one-page PDF goes straight to a new thread with the file and the rebuild-pdf skill", async ({ page }) => {
  const seen = await mockRebuildChat(page);
  await open(page, "sch");
  await page.locator("#menu-btn").click();
  await expect(menuEntry(page)).toBeEnabled();
  const chooser = page.waitForEvent("filechooser");
  const before = await page.evaluate(() => localStorage.getItem("netloom.chat.channel") ?? "");
  await menuEntry(page).click();
  const fc = await chooser;
  expect(await fc.element().getAttribute("accept")).toBe(".pdf,application/pdf");
  await fc.setFiles(DIVIDER);
  await expect.poll(() => seen.send.length).toBe(1);
  await expect(page.locator("#pdf-page-picker")).toHaveCount(0);
  expect(seen.attach).toHaveLength(1);
  expect(seen.attach[0].name).toBe("divider-power.pdf");
  expect(seen.send[0]).toMatchObject({ skill: "rebuild-pdf", text: "Rebuild the schematic from divider-power.pdf.", attachments: ["divider-power.pdf"] });
  expect(seen.send[0].channel).not.toBe(before);
  expect(await page.evaluate(() => localStorage.getItem("netloom.chat.channel"))).toBe(seen.send[0].channel);
  await expect(page.locator("#chat")).toBeVisible();
  await expect(page.locator("#toast")).not.toContainText("low confidence");
});

test("a PDF with several pages asks for the page; cancelling starts nothing", async ({ page }) => {
  const seen = await mockRebuildChat(page);
  await open(page, "sch");
  const pdf = pdfOf(["page one", "page two", "page three", "page four", "page five"]);
  await pickPdf(page, "board-rev-b.pdf", pdf);
  const dlg = page.locator("#pdf-page-picker");
  await expect(dlg).toBeVisible();
  await expect(dlg.locator(".pp-tile")).toHaveCount(5);
  await expect(dlg.locator(".pp-tile.sel")).toHaveAttribute("aria-label", "Page 1");
  await expect(dlg.locator("[data-go]")).toHaveText("Rebuild page 1");
  await expect.poll(() => dlg.locator("canvas.done").count()).toBe(5); // real thumbnails
  await dlg.locator("[data-close]").first().click();
  await expect(dlg).toHaveCount(0);
  await expect(page.locator("#menu-btn")).toBeFocused();
  // Esc cancels too
  await pickPdf(page, "board-rev-b.pdf", pdf);
  await expect(dlg).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(dlg).toHaveCount(0);
  await page.waitForTimeout(300);
  expect(seen.attach).toHaveLength(0);
  expect(seen.send).toHaveLength(0);
});

test("the chosen page of a multi-page PDF is named in the message", async ({ page }) => {
  const seen = await mockRebuildChat(page);
  await open(page, "sch");
  await pickPdf(page, "board-rev-b.pdf", pdfOf(["one", "two", "three", "four"]));
  const dlg = page.locator("#pdf-page-picker");
  await dlg.locator('.pp-tile[data-page="3"]').click();
  await expect(dlg.locator("[data-go]")).toHaveText("Rebuild page 3");
  await dlg.locator("[data-go]").click();
  await expect.poll(() => seen.send.length).toBe(1);
  expect(seen.send[0]).toMatchObject({ skill: "rebuild-pdf", text: "Rebuild the schematic from page 3 of board-rev-b.pdf." });
  expect(seen.attach[0].name).toBe("board-rev-b.pdf");
});

test("arrow keys move the selection and Enter starts the rebuild", async ({ page }) => {
  const seen = await mockRebuildChat(page);
  await open(page, "sch");
  await pickPdf(page, "b.pdf", pdfOf(["a", "b", "c", "d", "e", "f"]));
  const dlg = page.locator("#pdf-page-picker");
  await expect(dlg.locator(".pp-tile.sel")).toBeFocused();
  await page.keyboard.press("ArrowRight");
  await page.keyboard.press("ArrowDown"); // one row of four
  await expect(dlg.locator("[data-go]")).toHaveText("Rebuild page 6");
  await page.keyboard.press("Enter");
  await expect.poll(() => seen.send.length).toBe(1);
  expect(seen.send[0].text).toBe("Rebuild the schematic from page 6 of b.pdf.");
});

test("a page without a text layer starts the rebuild and toasts that the result is weak", async ({ page }) => {
  const seen = await mockRebuildChat(page);
  await open(page, "sch");
  await pickPdf(page, "scan.pdf", pdfOf(["has text", "", "more text"]));
  const dlg = page.locator("#pdf-page-picker");
  await dlg.locator('.pp-tile[data-page="2"]').click();
  await dlg.locator("[data-go]").click();
  await expect(page.locator("#toast")).toContainText("Page 2 has no text layer");
  await expect(page.locator("#toast")).toContainText("low confidence");
  await expect.poll(() => seen.send.length).toBe(1);
  expect(seen.send[0].text).toBe("Rebuild the schematic from page 2 of scan.pdf.");
});

test("a scanned PDF over 10 MB keeps the size toast: no low-confidence toast, nothing sent", async ({ page }) => {
  const seen = await mockRebuildChat(page);
  await open(page, "sch");
  const base = pdfOf([""]);
  // pad past the limit with trailing bytes (after %%EOF) so pdf.js still opens it
  const big = Buffer.concat([base, Buffer.alloc(10 * 1024 * 1024 + 1, 0x20)]);
  await pickPdf(page, "scan.pdf", big);
  const dlg = page.locator("#pdf-page-picker");
  if (await dlg.locator("[data-go]").isVisible().catch(() => false)) await dlg.locator("[data-go]").click();
  await expect(page.locator("#toast")).toContainText("scan.pdf: larger than 10 MB");
  await page.waitForTimeout(500);
  await expect(page.locator("#toast")).not.toContainText("low confidence");
  expect(seen.attach.length).toBe(0);
  expect(seen.send.length).toBe(0);
});

test("without an agent key the ask toast shows and no thread starts", async ({ page }) => {
  const seen = await mockRebuildChat(page, (body) => {
    body.modes = { ...body.modes, agent: false, backend: "hermes" };
  });
  await open(page, "sch");
  await pickPdf(page, "scan.pdf", pdfOf([""]));
  await expect(page.locator("#toast")).toContainText("needs a key");
  await expect(page.locator("#toast")).not.toContainText("low confidence");
  await page.waitForTimeout(300);
  expect(seen.attach).toHaveLength(0);
  expect(seen.send).toHaveLength(0);
});

test("a thread whose tool result names the missing requirements-pdf.txt shows that text", async ({ page }) => {
  const row = (id: string, tool: object | null, text: string) => ({ ts: "2026-11-19 10:00:00", role: "agent", id, text, ...(tool && { tool }) });
  await mockRebuildChat(page, (body) => {
    body.rows = [
      row("ab200001", { phase: "call", id: "k1", name: "run.pdf_to_schematic", args: { page: 1 }, started: Date.now() }, "→ run.pdf_to_schematic"),
      row("ab200002", { phase: "result", id: "k1", name: "run.pdf_to_schematic", status: "error", result: { error: "missing_dependency: install the optional PDF requirements with pip install -r requirements-pdf.txt" }, duration_ms: 90 }, ""),
      row("ab200003", null, "The PDF tools are not installed. Install requirements-pdf.txt and run the rebuild again."),
    ];
  });
  await open(page, "sch");
  await page.locator("#chat-btn").click();
  const panel = page.locator("#chat");
  await expect(panel.locator(".ch-msg.them").last()).toContainText("requirements-pdf.txt");
  await panel.locator(".ch-steps-head").click();
  await expect(panel.locator(".ch-tool-error")).toContainText("requirements-pdf.txt");
});

test("a finished rebuild shows its ghost parts and the report headings", async ({ page }) => {
  const report = "## Placeholders\n\nnone\n\n## Guessed values\n\nR2 is 10k, guessed from the symbol.\n\n## Unread nets\n\nnone\n\n## ERC result\n\n0 errors, 1 warning.";
  await mockRebuildChat(page, (body) => {
    body.rows = [{ ts: "2026-11-19 10:00:00", role: "agent", id: "ab300001", text: report }];
    body.ghosts = ["R1", "R2"].map((ref, i) => ({
      id: `g${i}`, ts: "", kind: "sch", file: "divider.kicad_sch", op: `add ${ref}`, class: "small", reason: "rebuilt from the PDF", ghost: { added: [{ ref }] },
    }));
  });
  await open(page, "sch");
  await page.locator("#chat-btn").click();
  const panel = page.locator("#chat");
  await expect(panel.locator(".ch-ghost")).toHaveCount(2);
  await expect(panel.locator(".ch-ghost").first()).toContainText("add R1");
  const heads = panel.locator(".ch-msg.them .md-h");
  await expect(heads).toHaveText(["Placeholders", "Guessed values", "Unread nets", "ERC result"]);
});
