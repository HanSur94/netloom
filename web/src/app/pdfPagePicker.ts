// Choose the page of a PDF that holds the schematic to rebuild. A one-page PDF
// needs no choice; a longer one opens a dialog with a thumbnail per page, drawn
// with the pdf.js that the datasheet viewer already bundles. Loaded on demand.

import type { PDFDocumentProxy } from "pdfjs-dist";
import { openPdf } from "./datasheetPdf";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

const THUMB_W = 122;
const THUMB_H = 86;
const COLUMNS = 4;

export interface PdfChoice {
  /** 1-based page the user chose. */
  page: number;
  pages: number;
  /** False when pdf.js finds no text on the page (a scan). */
  hasText: boolean;
}

/** Read the PDF, ask for a page when it has several; null when the user cancels.
 *  Rejects with the parser's message when the file is not a readable PDF. */
export async function pickPdfPage(file: File, returnFocus: HTMLElement | null): Promise<PdfChoice | null> {
  const task = openPdf({ data: new Uint8Array(await file.arrayBuffer()) });
  const doc = await task.promise;
  try {
    const pages = doc.numPages;
    const page = pages > 1 ? await choosePage(doc, file.name, returnFocus) : 1;
    if (page === null) return null;
    const text = await (await doc.getPage(page)).getTextContent();
    return { page, pages, hasText: text.items.length > 0 };
  } finally {
    void task.destroy();
  }
}

function choosePage(doc: PDFDocumentProxy, name: string, returnFocus: HTMLElement | null): Promise<number | null> {
  const pages = doc.numPages;
  return new Promise((resolve) => {
    let sel = 1;
    let closed = false;
    const el = document.createElement("div");
    el.className = "dlg-back";
    el.id = "pdf-page-picker";
    const tiles = Array.from({ length: pages }, (_, i) =>
      `<button type="button" class="pp-tile" role="radio" data-page="${i + 1}" aria-label="Page ${i + 1}"><canvas class="pp-thumb" width="${THUMB_W}" height="${THUMB_H}"></canvas><span class="pp-cap">Page ${i + 1}</span></button>`).join("");
    el.innerHTML = `<div class="dlg pp" role="dialog" aria-modal="true" aria-label="Choose the page to rebuild" tabindex="-1">
      <div class="dlg-head"><b>Choose the page to rebuild</b><span class="pp-file mono" title="${esc(name)}">${esc(name)}</span><button class="close" data-close title="Close (Esc)" aria-label="Close">×</button></div>
      <div class="pp-body">
        <p class="pp-hint">This PDF has ${pages} pages. Pick the page that holds the schematic: the rebuild reads one page.</p>
        <div class="pp-grid" role="radiogroup" aria-label="Pages">${tiles}</div>
      </div>
      <div class="dlg-foot"><span class="pp-note">Starts a new agent thread with the PDF attached.</span><span class="spacer"></span><button class="btn" data-close>Cancel</button><button class="btn primary" data-go></button></div>
    </div>`;
    document.body.appendChild(el);
    const all = [...el.querySelectorAll<HTMLButtonElement>(".pp-tile")];
    const go = el.querySelector<HTMLButtonElement>("[data-go]")!;

    const select = (n: number, focus = true) => {
      sel = Math.min(pages, Math.max(1, n));
      all.forEach((t, i) => {
        const on = i + 1 === sel;
        t.classList.toggle("sel", on);
        t.setAttribute("aria-checked", String(on));
        t.tabIndex = on ? 0 : -1;
      });
      go.textContent = `Rebuild page ${sel}`;
      if (focus) all[sel - 1].focus();
    };
    const finish = (page: number | null) => {
      if (closed) return;
      closed = true;
      el.remove();
      returnFocus?.focus();
      resolve(page);
    };

    el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      if (t === el || t.closest("[data-close]")) return finish(null);
      if (t.closest("[data-go]")) return finish(sel);
      const tile = t.closest<HTMLElement>(".pp-tile");
      if (tile) select(Number(tile.dataset.page));
    });
    el.addEventListener("dblclick", (e) => {
      const tile = (e.target as HTMLElement).closest<HTMLElement>(".pp-tile");
      if (tile) finish(Number(tile.dataset.page));
    });
    el.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.key === "Escape") return finish(null);
      const onTile = (e.target as HTMLElement).closest(".pp-tile");
      if (onTile) {
        const step = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -COLUMNS, ArrowDown: COLUMNS }[e.key];
        if (step) {
          e.preventDefault();
          return select(sel + step);
        }
        if (e.key === "Enter") {
          e.preventDefault();
          return finish(sel);
        }
      }
      if (e.key === "Tab") {
        const ring = [all[sel - 1], ...el.querySelectorAll<HTMLElement>("button.btn, button.close")];
        const at = ring.indexOf(document.activeElement as HTMLElement);
        e.preventDefault();
        ring[(at + (e.shiftKey ? ring.length - 1 : 1)) % ring.length].focus();
      }
    });

    select(1);
    void drawThumbs(doc, all, () => closed);
  });
}

/** One page after the other, so the dialog is usable at once and the thumbnails fill in. */
async function drawThumbs(doc: PDFDocumentProxy, tiles: HTMLElement[], stopped: () => boolean): Promise<void> {
  for (let n = 1; n <= tiles.length && !stopped(); n++) {
    try {
      const page = await doc.getPage(n);
      if (stopped()) return;
      const canvas = tiles[n - 1].querySelector<HTMLCanvasElement>("canvas")!;
      const base = page.getViewport({ scale: 1 });
      const scale = Math.min(THUMB_W / base.width, THUMB_H / base.height);
      const view = page.getViewport({ scale });
      const tmp = document.createElement("canvas");
      tmp.width = Math.max(1, Math.round(view.width));
      tmp.height = Math.max(1, Math.round(view.height));
      await page.render({ canvasContext: tmp.getContext("2d")!, viewport: view, canvas: tmp }).promise;
      const ctx = canvas.getContext("2d")!;
      ctx.fillStyle = "#fff"; // the sheet of paper, whatever the theme
      ctx.fillRect(0, 0, THUMB_W, THUMB_H);
      ctx.drawImage(tmp, Math.round((THUMB_W - tmp.width) / 2), Math.round((THUMB_H - tmp.height) / 2));
      canvas.classList.add("done");
    } catch {
      // a page that does not draw keeps its blank box; it can still be chosen
    }
  }
}
