/// <reference types="vite/client" />
// The pages of a datasheet, drawn with pdf.js. This module (and with it the
// library and its worker) is loaded only when a datasheet is opened; everything
// comes from the app's own bundle, nothing from a CDN.

import * as pdfjs from "pdfjs-dist";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";

pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;

// character maps, the 14 standard fonts and the image decoders, copied next to
// the bundle by the build (vite.config.ts)
const ASSETS = `${import.meta.env.BASE_URL}pdfjs/`;
const CSS_UNITS = 96 / 72; // PDF points -> CSS pixels at 100 %
const GAP = 12;

/** Open a PDF, from a URL or from its bytes, with the app's own asset paths. */
export function openPdf(src: { url: string } | { data: Uint8Array }): pdfjs.PDFDocumentLoadingTask {
  return pdfjs.getDocument({
    ...src, cMapUrl: `${ASSETS}cmaps/`, cMapPacked: true,
    standardFontDataUrl: `${ASSETS}standard_fonts/`, wasmUrl: `${ASSETS}wasm/`, iccUrl: `${ASSETS}iccs/`,
  });
}

export class PdfPages {
  private doc: pdfjs.PDFDocumentProxy | null = null;
  private task: pdfjs.PDFDocumentLoadingTask | null = null;
  private views: HTMLElement[] = [];
  private base: [number, number] = [612, 792]; // size of page 1 in points
  private zoom = 0; // percent; 0 = fit the width
  private generation = 0;
  private rendering = new Map<number, pdfjs.RenderTask>();
  private observer: IntersectionObserver | null = null;
  private current = 1;
  private onScroll = () => this.track();

  constructor(private host: HTMLElement, private onPage: (page: number) => void) {}

  get pages(): number {
    return this.doc?.numPages ?? 0;
  }

  /** Load a PDF; rejects with the parser's message when it is not readable. */
  async load(url: string): Promise<void> {
    this.destroy();
    this.task = openPdf({ url });
    const doc = await this.task.promise;
    this.doc = doc;
    const first = (await doc.getPage(1)).getViewport({ scale: 1 });
    this.base = [first.width, first.height];
    this.host.addEventListener("scroll", this.onScroll, { passive: true });
    this.layout();
  }

  /** CSS pixels per PDF point for the current zoom. */
  private scale(): number {
    if (this.zoom) return (this.zoom / 100) * CSS_UNITS;
    return Math.max(0.2, (this.host.clientWidth - 2 * GAP - 16) / this.base[0]);
  }

  /** One placeholder per page; a page is drawn when it comes near the view. */
  private layout(): void {
    const doc = this.doc;
    if (!doc) return;
    this.generation++;
    for (const task of this.rendering.values()) task.cancel();
    this.rendering.clear();
    this.observer?.disconnect();
    const scale = this.scale();
    this.views = Array.from({ length: doc.numPages }, (_, i) => {
      const view = document.createElement("div");
      view.className = "ds-pageview";
      view.dataset.pageview = String(i + 1);
      view.style.width = `${Math.floor(this.base[0] * scale)}px`;
      view.style.height = `${Math.floor(this.base[1] * scale)}px`;
      return view;
    });
    this.host.replaceChildren(...this.views);
    this.observer = new IntersectionObserver((entries) => {
      for (const e of entries) if (e.isIntersecting) void this.draw(Number((e.target as HTMLElement).dataset.pageview));
    }, { root: this.host, rootMargin: "400px 0px" });
    this.views.forEach((v) => this.observer!.observe(v));
  }

  private async draw(number: number): Promise<void> {
    const doc = this.doc;
    const view = this.views[number - 1];
    const generation = this.generation;
    if (!doc || !view || view.dataset.drawn === String(generation)) return;
    view.dataset.drawn = String(generation);
    try {
      const page = await doc.getPage(number);
      if (generation !== this.generation) return;
      const viewport = page.getViewport({ scale: this.scale() });
      const ratio = window.devicePixelRatio || 1; // drawn at device pixels: sharp at every zoom
      const canvas = document.createElement("canvas");
      canvas.width = Math.floor(viewport.width * ratio);
      canvas.height = Math.floor(viewport.height * ratio);
      canvas.style.width = `${Math.floor(viewport.width)}px`;
      canvas.style.height = `${Math.floor(viewport.height)}px`;
      view.style.width = canvas.style.width;
      view.style.height = canvas.style.height;
      const task = page.render({ canvas, viewport, transform: ratio !== 1 ? [ratio, 0, 0, ratio, 0, 0] : undefined });
      this.rendering.set(number, task);
      await task.promise;
      this.rendering.delete(number);
      if (generation === this.generation) view.replaceChildren(canvas);
    } catch (err) {
      this.rendering.delete(number);
      if (generation !== this.generation || (err as { name?: string })?.name === "RenderingCancelledException") return;
      view.textContent = `page ${number} could not be drawn`;
    }
  }

  private track(): void {
    const mark = this.host.scrollTop + this.host.clientHeight * 0.35;
    let page = 1;
    for (let i = 0; i < this.views.length; i++) if (this.views[i].offsetTop <= mark) page = i + 1;
    if (page !== this.current) {
      this.current = page;
      this.onPage(page);
    }
  }

  goTo(page: number): void {
    const view = this.views[page - 1];
    if (!view) return;
    this.current = page;
    this.host.scrollTop = view.offsetTop - GAP;
    void this.draw(page);
  }

  /** Zoom in percent (0: fit the width); pages are drawn again at the new size. */
  setZoom(zoom: number): void {
    this.zoom = zoom;
    const page = this.current;
    this.layout();
    this.goTo(page);
  }

  destroy(): void {
    this.generation++;
    this.host.removeEventListener("scroll", this.onScroll);
    this.observer?.disconnect();
    for (const task of this.rendering.values()) task.cancel();
    this.rendering.clear();
    this.views = [];
    void this.task?.destroy();
    this.task = null;
    this.doc = null;
  }
}
