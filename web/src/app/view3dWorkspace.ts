// 3D workspace: the board as kicad-cli exports it (glTF), reloaded when the
// board file changes. three.js is loaded on first use (own chunk).

import { board3dInfo, boardGlbUrl, DocChanged, exportStatus, fetchBoard, sendCommands, startExport3d } from "../api/client";
import type { ExportFormat, PcbDocument, Pt } from "../api/types";
import { ModelPanel } from "./modelPanel";
import type { Board3D } from "../board3d/view3d";
import { VIEW_PX_PER_MM, type AppContext, type Workspace } from "./context";
import { toStage } from "../editor/canvasView";
import { Export3DTracker, renderJobs } from "./export3d";

const HIGHLIGHT_KEY = "netloom.3d.highlightCopper";
function readHighlight(): boolean {
  try { return localStorage.getItem(HIGHLIGHT_KEY) === "1"; } catch { return false; }
}

export class View3DWorkspace implements Workspace {
  readonly id = "3d" as const;
  readonly fileKind = "pcb" as const;
  file = "";
  private view: Board3D | null = null;
  private dirty = true;
  private exports: Export3DTracker;
  private doc: PcbDocument | null = null;
  private thickness = 1.6;
  private highlight = false;
  private models: ModelPanel;

  constructor(private el: HTMLElement, private ctx: AppContext) {
    el.querySelector("[data-act=fit]")?.addEventListener("click", () => this.view?.frameModel());
    el.querySelector("[data-act=top]")?.addEventListener("click", () => this.view?.view("top"));
    el.querySelector("[data-act=bottom]")?.addEventListener("click", () => this.view?.view("bottom"));
    const hl = el.querySelector("[data-act=highlight-copper]") as HTMLElement | null;
    const setHighlight = (on: boolean): void => {
      hl?.setAttribute("aria-pressed", String(on));
      this.highlight = on;
      this.view?.setHighlight(on);
    };
    setHighlight(readHighlight());
    hl?.addEventListener("click", () => {
      const on = hl.getAttribute("aria-pressed") !== "true";
      setHighlight(on);
      try { localStorage.setItem(HIGHLIGHT_KEY, on ? "1" : "0"); } catch { /* private mode */ }
    });
    el.querySelector("[data-act=reload]")?.addEventListener("click", () => {
      this.dirty = true;
      void this.load(true);
    });
    this.models = new ModelPanel(el.querySelector(".model3d") as HTMLElement, {
      doc: () => this.doc,
      thickness: () => this.thickness,
      partBox: (ref) => this.view?.partBox(ref) ?? null,
      preview: (ref, m) => this.view?.previewPart(ref, m),
      save: async (fp, t) => {
        try {
          await sendCommands<PcbDocument>("pcb", this.file, [{ op: "set-footprint-model", uuid: fp.uuid, offset: t.offset, rotate: t.rotate, scale: t.scale }]);
          ctx.status(`${fp.ref}: 3D model transform saved`);
          this.dirty = true;
          void this.load(true);
          return true;
        } catch (err) {
          ctx.toast(`3D model: ${err instanceof Error ? err.message : err}`, true);
          return false;
        }
      },
      toast: (t, bad) => ctx.toast(t, bad),
    });
    el.querySelector("[data-act=model]")?.addEventListener("click", () => this.models.toggle());
    const panel = el.querySelector(".export3d") as HTMLElement;
    const buttons = el.querySelectorAll<HTMLButtonElement>("[data-export]");
    this.exports = new Export3DTracker({
      start: startExport3d,
      status: exportStatus,
      log: (t, bad) => ctx.toast(t, bad),
      wait: (ms) => new Promise((r) => setTimeout(r, ms)),
      changed: () => {
        panel.hidden = !this.exports.jobs.length;
        panel.innerHTML = renderJobs(this.exports.jobs);
        buttons.forEach((b) => (b.disabled = this.exports.busy));
      },
    });
    buttons.forEach((b) => b.addEventListener("click", () => void this.exportBoard(b.dataset.export as ExportFormat)));
  }

  /** STEP / VRML export of a board (default: the one open here), shown in the panel. */
  async exportBoard(format: ExportFormat, file = this.file || this.ctx.files("pcb")[0]?.path || ""): Promise<void> {
    if (!file) return this.ctx.toast("3D export: no board in the project", true);
    await this.exports.start(file, format);
  }

  /** Open the model alignment panel on one part (as soon as the board is loaded). */
  alignModel(ref: string): void {
    this.pendingModel = ref;
    if (this.doc && !this.dirty) this.openPending();
  }

  private pendingModel = "";

  private openPending(): void {
    if (!this.pendingModel) return;
    this.models.open(this.pendingModel);
    this.pendingModel = "";
  }

  private async ensureView(): Promise<Board3D> {
    if (!this.view) {
      const { Board3D } = await import("../board3d/view3d");
      this.view = new Board3D(this.el.querySelector(".view3d") as HTMLElement, (t, bad) => (bad ? this.ctx.toast(t, true) : this.ctx.status(t)));
      this.view.setHighlight(this.highlight);
    }
    return this.view;
  }

  show(): void {
    this.el.hidden = false;
    void this.ensureView().then((v) => {
      if (this.el.hidden) return;
      v.show();
      if (this.dirty) void this.load(true);
    });
  }

  hide(): void {
    this.el.hidden = true;
    this.view?.hide();
  }

  async setFile(file: string): Promise<void> {
    this.file = file;
    this.dirty = true;
    if (!this.el.hidden) await this.load(false);
  }

  private loading: Promise<void> | null = null;
  private again = false;

  /** One load at a time: a change that arrives during an export is loaded right after it. */
  async load(_keepView: boolean): Promise<void> {
    if (this.loading) {
      this.again = true;
      return this.loading;
    }
    this.loading = (async () => {
      do {
        this.again = false;
        await this.loadOnce();
      } while (this.again);
    })();
    try {
      await this.loading;
    } finally {
      this.loading = null;
    }
  }

  private async loadOnce(): Promise<void> {
    try {
      const doc = await fetchBoard(this.file || undefined);
      this.file = doc.file;
      this.ctx.meta("3d", `${doc.footprints.length} footprints, 3D via kicad-cli`, doc.rev.slice(0, 8));
      this.dirty = false;
      const view = await this.ensureView();
      const info = await board3dInfo(doc.file);
      if (!(await view.load(boardGlbUrl(doc.file, doc.rev), info.mask_color))) return;   // the old export stays, with its document
      view.setPlaceholders(info.missing, info.thickness);
      this.missing(info.missing, info.with_model.length);
      this.doc = doc;
      this.thickness = info.thickness;
      this.models.refresh();
      this.openPending();
    } catch (err) {
      this.ctx.toast(`3D: ${err instanceof Error ? err.message : err}`, true);
    }
  }

  /** Footprints shown as stand-in boxes, with the reason (file not found …). */
  private missing(list: { ref: string; reason: string }[], withModel: number): void {
    const el = this.el.querySelector(".missing3d") as HTMLElement;
    const esc = (s: string) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);
    el.hidden = !list.length;
    el.innerHTML = `<details><summary>${list.length} part${list.length === 1 ? "" : "s"} without 3D model <span class="sub">(amber boxes, ${withModel} with model)</span></summary>` +
      `<table class="pins">${list.map((m) => `<tr><td>${esc(m.ref)}</td><td class="sub">${esc(m.reason)}</td></tr>`).join("")}</table></details>`;
  }

  onChanged(ev: DocChanged): void {
    if (ev.kind !== "pcb" || (this.file && ev.file !== this.file)) return;
    this.dirty = true;
    if (!this.el.hidden) void this.load(true);
  }

  key(e: KeyboardEvent): boolean {
    if (e.key === "t" || e.key === "T") this.view?.view("top");
    else if (e.key === "b" || e.key === "B") this.view?.view("bottom");
    else return false;
    return true;
  }

  find(): boolean {
    return false;
  }

  fit(): void {
    this.view?.frameModel();
  }

  toScreen(p: Pt): Pt | null {
    if (this.el.hidden || !this.view) return null;
    const q = this.view.project(p[0], p[1]);
    return q && toStage(this.el.querySelector(".view3d") as HTMLElement, q);
  }

  viewState(): { area: [number, number, number, number]; zoom: number; selection: string[] } | null {
    const v = this.view?.visibleArea();
    return v ? { area: v.area, zoom: v.pxPerMm / VIEW_PX_PER_MM, selection: [] } : null;
  }

  themeChanged(): void {
    this.view?.applyTheme();
  }
}
