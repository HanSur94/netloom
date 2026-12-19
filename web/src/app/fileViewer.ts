// Viewers for project files the editor has no view for, opened from the Files
// tab: PDFs (pdf.js, the datasheet renderer), images and a details panel.
// A closable overlay over the main view; nothing here is persisted.

import { ApiError, fileRawUrl, revealFile } from "../api/client";
import type { FileNode } from "../api/types";
import { humanSize } from "./filesModel";
import type { ViewerKind } from "./filesModel";
import type { PdfPages } from "./datasheetPdf";

export interface FileViewerHost {
  toast(text: string, bad?: boolean): void;
}

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

export class FileViewer {
  private pdf: PdfPages | null = null;
  private token = 0;
  /** Set once the server said reveal is unsupported: the action stays hidden for the session. */
  private revealGone = false;

  constructor(private el: HTMLElement, private host: FileViewerHost) {
    el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      if (t.closest(".fv-close")) this.close();
      else if (t.closest(".fv-copy")) void this.copy();
      else if (t.closest(".fv-reveal")) void this.reveal();
    });
  }

  get visible(): boolean {
    return !this.el.hidden;
  }

  /** Show a file in the viewer of its kind (pdf, image or details). */
  open(node: FileNode, kind: Exclude<ViewerKind, "editor">): void {
    this.dispose();
    const token = this.token;
    const head = `<div class="fv-head"><span class="fv-name mono" title="${esc(node.path)}">${esc(node.name)}</span><button type="button" class="fv-close" title="Close" aria-label="Close viewer">×</button></div>`;
    this.el.dataset.kind = kind;
    this.el.dataset.path = node.path;
    this.el.setAttribute("aria-label", node.name);
    if (kind === "pdf") {
      this.el.innerHTML = `${head}<div class="fv-pdf"></div>`;
      this.el.hidden = false;
      void this.loadPdf(node.path, token);
    } else if (kind === "image") {
      this.el.innerHTML = `${head}<div class="fv-image"><img alt="${esc(node.name)}" src="${esc(fileRawUrl(node.path))}"></div>`;
      this.el.hidden = false;
    } else {
      this.el.innerHTML = `${head}<div class="fv-details">${this.detailsHtml(node)}</div>`;
      this.el.hidden = false;
    }
  }

  close(): void {
    this.dispose();
    this.el.hidden = true;
    this.el.replaceChildren();
    delete this.el.dataset.kind;
    delete this.el.dataset.path;
  }

  private dispose(): void {
    this.token++;
    this.pdf?.destroy();
    this.pdf = null;
  }

  private async loadPdf(path: string, token: number): Promise<void> {
    const host = this.el.querySelector<HTMLElement>(".fv-pdf")!;
    try {
      const { PdfPages } = await import("./datasheetPdf"); // pdf.js: its own chunk
      if (token !== this.token) return;
      const pages = new PdfPages(host, () => undefined);
      this.pdf = pages;
      await pages.load(fileRawUrl(path));
    } catch (err) {
      if (token !== this.token) return;
      host.textContent = `The PDF could not be read: ${err instanceof Error ? err.message : err}`;
    }
  }

  private detailsHtml(node: FileNode): string {
    const row = (k: string, v: string, cls: string) => `<dt>${k}</dt><dd class="${cls}">${esc(v)}</dd>`;
    return `<dl class="fv-meta">${row("Name", node.name, "fv-v-name")}${row("Size", node.size === undefined ? "—" : humanSize(node.size), "fv-v-size")}${row("Modified", node.modified || "—", "fv-v-date")}${row("Path", node.path, "fv-v-path mono")}</dl>
      <div class="fv-actions"><button type="button" class="fv-copy">Copy path</button>${this.revealGone ? "" : '<button type="button" class="fv-reveal">Reveal in Finder</button>'}</div>`;
  }

  private async copy(): Promise<void> {
    const path = this.el.dataset.path!;
    try {
      await navigator.clipboard.writeText(path);
      this.host.toast(`Copied path ${path}`);
    } catch (err) {
      this.host.toast(`Could not copy the path: ${err instanceof Error ? err.message : err}`, true);
    }
  }

  private async reveal(): Promise<void> {
    const path = this.el.dataset.path!;
    try {
      const unsupported = await revealFile(path);
      if (unsupported === null) return;
      this.revealGone = true;
      this.el.querySelector(".fv-reveal")?.remove();
      this.host.toast(`Reveal in Finder: ${unsupported}`, true);
    } catch (err) {
      this.host.toast(`Reveal in Finder failed: ${err instanceof ApiError ? err.message : err}`, true);
    }
  }
}
