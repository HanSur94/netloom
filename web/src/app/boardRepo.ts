// "Open from BoardRepo": paste a board URL, look at a read-only preview built from the
// server's payload only (never the open project), then clone it or close (which discards).
import { boardRepoClone, boardRepoDiscard, boardRepoGlbUrl, boardRepoPreview } from "../api/client";
import type { BoardRepoEnvelope } from "../api/types";
import type { Board3D } from "../board3d/view3d";
import { cloneErrorText, fetchErrorText, glbErrorText, previewModel, type PreviewFile, type PreviewModel } from "./boardRepoModel";

export type Stage = "prompt" | "loading" | "preview";
export type GlbState = { status: "idle" } | { status: "loading" | "ok"; file: string } | { status: "error"; file: string; message: string };

export interface BoardRepoDeps {
  preview(url: string): Promise<BoardRepoEnvelope>;
  discard(previewId: string): Promise<unknown>;
  clone(url: string, previewId: string): Promise<unknown>;
  glbUrl(previewId: string, file: string): string;
  /** Load the GLB of `url` into the 3D view; rejects (with `status` for an HTTP failure) when it cannot. */
  showGlb(url: string): Promise<void>;
  hideGlb(): void;
  /** Show a normalized payload document read-only in the schematic / PCB workspace; `back` is called when that preview ends. */
  showDocument(kind: "sch" | "pcb", doc: unknown, label: string, back: () => void): void;
  /** End a read-only preview this flow started. */
  endDocument(): void;
  /** The server has switched to the cloned project: open it as the welcome list does (page reload). */
  openClone(): void;
  toast(text: string, bad?: boolean): void;
}

/** The routes of the open BoardRepo flow, bound to the client. */
export const clientDeps = (): Pick<BoardRepoDeps, "preview" | "discard" | "clone" | "glbUrl"> => ({
  preview: boardRepoPreview,
  discard: boardRepoDiscard,
  clone: (url, id) => boardRepoClone(url, id),
  glbUrl: boardRepoGlbUrl,
});

/** The flow's state and decisions; the DOM view only renders it. */
export class BoardRepoFlow {
  stage: Stage = "prompt";
  url = "";
  model: PreviewModel | null = null;
  /** An error or notice shown in the view. */
  message = "";
  /** The sch/pcb file shown read-only in the canvas (the view is out of the way meanwhile). */
  viewing: string | null = null;
  glb: GlbState = { status: "idle" };
  busy = false;
  isOpen = false;
  private seq = 0;
  private glbSeq = 0;

  constructor(private deps: BoardRepoDeps, private changed: () => void = () => undefined) {}

  start(): void {
    this.reset();
    this.isOpen = true;
    this.changed();
  }

  private reset(): void {
    this.seq++;
    this.glbSeq++;
    this.stage = "prompt";
    this.model = null;
    this.message = "";
    this.viewing = null;
    this.glb = { status: "idle" };
    this.busy = false;
  }

  async open(url: string): Promise<void> {
    url = url.trim();
    if (!url || this.busy) return;
    const mine = ++this.seq;
    this.url = url;
    this.busy = true;
    this.stage = "loading";
    this.message = "";
    this.changed();
    try {
      const env = await this.deps.preview(url);
      const model = previewModel(env);
      if (mine !== this.seq) { void this.deps.discard(model.previewId).catch(() => undefined); return; } // closed while loading
      this.model = model;
      this.stage = "preview";
    } catch (err) {
      if (mine !== this.seq) return;
      this.stage = "prompt";
      this.message = fetchErrorText(err);
    }
    this.busy = false;
    this.changed();
  }

  /** Show a schematic or board of the preview read-only in the canvas. */
  showFile(path: string): void {
    const f: PreviewFile | undefined = this.model?.files.find((x) => x.path === path);
    if (!f || !f.viewable || !f.document || (f.kind !== "sch" && f.kind !== "pcb")) return;
    this.endViewing();
    this.viewing = path;
    this.message = "";
    this.deps.showDocument(f.kind, f.document, `BoardRepo preview: ${this.model!.header.name ?? "board"} - ${f.path}`, () => this.viewingEnded(path));
    this.changed();
  }

  private viewingEnded(path: string): void {
    if (this.viewing !== path) return;
    this.viewing = null;
    this.changed();
  }

  private endViewing(): void {
    if (this.viewing === null) return;
    this.viewing = null;
    this.deps.endDocument();
  }

  async show3d(file: string): Promise<void> {
    if (!this.model) return;
    const mine = ++this.glbSeq;
    this.glb = { status: "loading", file };
    this.changed();
    try {
      await this.deps.showGlb(this.deps.glbUrl(this.model.previewId, file));
      if (mine !== this.glbSeq) return;
      this.glb = { status: "ok", file };
    } catch (err) {
      if (mine !== this.glbSeq) return;
      this.deps.hideGlb();
      this.glb = { status: "error", file, message: glbErrorText((err as { status?: number })?.status) };
    }
    this.changed();
  }

  async clone(): Promise<void> {
    if (!this.model || this.busy) return;
    const mine = this.seq;
    this.busy = true;
    this.message = "";
    this.changed();
    try {
      await this.deps.clone(this.url, this.model.previewId);
    } catch (err) {
      if (mine === this.seq) { this.busy = false; this.message = cloneErrorText(err); this.changed(); }
      return;
    }
    // the clone is the project now; the scratch preview is no longer needed
    this.finish();
    this.deps.openClone();
  }

  /** Close the preview: ends the read-only view, discards on the server. */
  async close(): Promise<void> {
    if (!this.isOpen) return;
    const id = this.model?.previewId;
    this.finish();
    if (!id) return;
    try {
      await this.deps.discard(id);
    } catch (err) {
      this.deps.toast(`BoardRepo: ${err instanceof Error ? err.message : err}`, true);
    }
  }

  private finish(): void {
    this.endViewing();
    this.deps.hideGlb();
    this.reset();
    this.isOpen = false;
    this.changed();
  }
}

const esc = (s: unknown) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);

export interface BoardRepoHost {
  showDocument: BoardRepoDeps["showDocument"];
  endDocument: BoardRepoDeps["endDocument"];
  openClone: BoardRepoDeps["openClone"];
  toast: BoardRepoDeps["toast"];
}

/** The overlay: URL prompt, then the preview. Everything from the payload is escaped or set as text. */
export class BoardRepoView {
  private flow: BoardRepoFlow;
  private glbHost = document.createElement("div");
  private view3d: Board3D | null = null;

  constructor(private el: HTMLElement, private host: BoardRepoHost) {
    this.glbHost.className = "br-3d";
    this.flow = new BoardRepoFlow({
      ...clientDeps(), ...host,
      showGlb: (url) => this.loadGlb(url),
      hideGlb: () => this.view3d?.hide(),
    }, () => this.render());
    el.addEventListener("click", (e) => void this.click(e.target as HTMLElement));
    el.addEventListener("submit", (e) => {
      e.preventDefault();
      void this.flow.open(el.querySelector<HTMLInputElement>(".br-url")?.value ?? "");
    });
    el.addEventListener("change", (e) => {
      const sel = e.target as HTMLSelectElement;
      if (sel.classList.contains("br-pcb")) void this.flow.show3d(sel.value);
    });
  }

  /** True while the overlay is on screen (not while a file of the preview is shown in the canvas). */
  get visible(): boolean { return this.flow.isOpen && this.flow.viewing === null; }
  open(): void { this.flow.start(); }
  close(): void { void this.flow.close(); }

  private async click(t: HTMLElement): Promise<void> {
    const b = t.closest<HTMLElement>("[data-br]");
    if (!b) return;
    switch (b.dataset.br) {
      case "close": return void this.flow.close();
      case "clone": return void this.flow.clone();
      case "file": return this.flow.showFile(b.dataset.path!);
      case "3d": return void this.flow.show3d(b.dataset.path!);
    }
  }

  private async loadGlb(url: string): Promise<void> {
    const res = await fetch(url);
    if (!res.ok) throw Object.assign(new Error(`http ${res.status}`), { status: res.status });
    const blobUrl = URL.createObjectURL(await res.blob());
    try {
      if (!this.view3d) {
        const { Board3D } = await import("../board3d/view3d");
        this.view3d = new Board3D(this.glbHost, (t, bad) => { if (bad) this.host.toast(t, true); });
      }
      this.view3d.show();
      if (!(await this.view3d.load(blobUrl))) throw new Error("load failed");
    } finally {
      URL.revokeObjectURL(blobUrl);
    }
  }

  private render(): void {
    const f = this.flow;
    this.el.hidden = !this.visible;
    if (!f.isOpen) { this.el.textContent = ""; return; }
    const msg = f.message ? `<div class="err br-msg" role="alert">${esc(f.message)}</div>` : "";
    if (f.stage !== "preview" || !f.model) {
      this.el.innerHTML = `<div class="br-shell"><div class="br-top"><h2>Open from BoardRepo</h2><button class="btn small" data-br="close" aria-label="Close">×</button></div>
        <form class="br-form"><input class="br-url mono" type="text" required placeholder="boardrepo.com/owner/board" aria-label="BoardRepo board link" value="${esc(f.url)}"${f.busy ? " disabled" : ""}>
        <button class="btn primary" type="submit"${f.busy ? " disabled" : ""}>${f.stage === "loading" ? "Loading…" : "Preview"}</button></form>${msg}
        <div class="sub">The board is shown read-only. Nothing is added to your project until you clone it.</div></div>`;
      return;
    }
    const m = f.model;
    const h = m.header;
    const dis = f.busy ? " disabled" : "";
    const files = m.files.filter((x) => x.kind === "sch" || x.kind === "pcb").map((x) => x.viewable
      ? `<li><button class="btn small" data-br="file" data-path="${esc(x.path)}"${f.viewing === x.path ? " aria-current=true" : ""}>${esc(x.path)}</button> <span class="sub">${x.kind === "sch" ? "schematic" : "board"}</span></li>`
      : `<li><span class="mono">${esc(x.path)}</span> <span class="err br-file-err">${esc(x.error)}</span></li>`).join("");
    const pcbs = m.pcbFiles;
    const g = f.glb;
    const glbNote = g.status === "error" ? `<div class="err br-msg" role="alert">${esc(g.message)}</div>` : g.status === "loading" ? '<div class="sub">Loading the 3D model…</div>' : "";
    const select = pcbs.length > 1 ? `<select class="br-pcb" aria-label="Board for the 3D view">${pcbs.map((p) => `<option value="${esc(p)}"${g.status !== "idle" && g.file === p ? " selected" : ""}>${esc(p)}</option>`).join("")}</select>` : "";
    const threeD = pcbs.length ? `<section class="br-sec"><h3>3D</h3><div class="br-3d-row">${select}<button class="btn small" data-br="3d" data-path="${esc(g.status === "idle" ? pcbs[0] : g.file)}">Show 3D model</button></div>${glbNote}<div class="br-3d-slot"${g.status === "ok" || g.status === "loading" ? "" : " hidden"}></div></section>` : "";
    const bom = m.bom.rows.length ? `<table class="pins br-bom"><thead><tr><th>Refs</th><th>Value</th><th>Footprint</th><th>Qty</th></tr></thead><tbody>${m.bom.rows.map((r) => `<tr><td class="mono">${esc(r.refs.join(", "))}</td><td>${esc(r.value)}</td><td class="mono">${esc(r.footprint)}</td><td>${esc(r.quantity)}</td></tr>`).join("")}</tbody></table>` : '<div class="sub">No parts listed.</div>';
    this.el.innerHTML = `<div class="br-shell"><div class="br-top">
        <div><h2 class="br-name">${esc(h.name ?? "Untitled board")}</h2>
        <div class="br-meta">${h.author ? `<span>by ${esc(h.author)}</span>` : ""}${h.license ? `<span class="chip mono">${esc(h.license)}</span>` : ""}${h.version ? `<span class="chip mono">v${esc(h.version)}</span>` : ""}</div></div>
        <div class="br-actions"><button class="btn primary" data-br="clone"${dis}>Clone</button><button class="btn" data-br="close">Close</button></div></div>${msg}
      <section class="br-sec"><h3>Files</h3><ul class="br-files">${files || '<li class="sub">No schematic or board files.</li>'}</ul></section>
      ${threeD}
      <section class="br-sec"><h3>Bill of materials</h3><div class="br-untrusted">${esc(m.bom.label)}</div>${bom}</section>
      <section class="br-sec"><h3>README</h3>${m.readme ? `<div class="br-untrusted">${esc(m.readme.label)}</div><pre class="br-readme"></pre>` : '<div class="sub">No README.</div>'}</section></div>`;
    const readme = this.el.querySelector(".br-readme");
    if (readme && m.readme) readme.textContent = m.readme.text;
    this.el.querySelector(".br-3d-slot")?.appendChild(this.glbHost);
  }
}
