// Diagram workspace: the project's saved Mermaid files (docs/diagrams/*.mmd),
// one in a text box with a live preview beside it. The preview goes through
// the lazy mermaid loader, so the library is only fetched once a diagram is shown.

import { listDiagrams, readDiagram, saveDiagram, type DocChanged } from "../api/client";
import type { Pt } from "../api/types";
import type { AppContext, Workspace } from "./context";
import { diagramHtml, mermaid, type Diagram } from "./mermaid";

export interface DiagramDeps {
  list(): Promise<string[]>;
  read(file: string): Promise<string>;
  save(file: string, source: string): Promise<void>;
  render(source: string): Promise<Diagram>;
  toast(text: string, bad?: boolean): void;
}

export interface DiagramState {
  files: string[];
  file: string;
  source: string;
  dirty: boolean;
  /** null: nothing shown yet */
  preview: Diagram | null;
}

const msg = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** The logic of the view without the DOM: file list, source, preview or error, saving. */
export class DiagramModel {
  state: DiagramState = { files: [], file: "", source: "", dirty: false, preview: null };
  private seq = 0;
  private want = ""; // the file most recently asked for, even while it is still being read

  constructor(private deps: DiagramDeps) {}

  /** Re-read the list; keeps the open file, else opens the first. */
  async refresh(): Promise<void> {
    try {
      this.state.files = await this.deps.list();
    } catch (e) {
      this.deps.toast(`diagrams: ${msg(e)}`, true);
      return;
    }
    if (!this.state.files.length) {
      this.state.file = "";
      this.state.source = "";
      this.state.dirty = false;
      this.state.preview = null;
      return;
    }
    const keep = this.want || this.state.file;
    await this.open(keep && (this.state.files.includes(keep) || keep === this.want) ? keep : this.state.files[0]);
  }

  /** Show a file with its stored source (also one the list does not know yet). */
  async open(file: string): Promise<void> {
    const token = ++this.seq;
    this.want = file;
    let source: string;
    try {
      if (!this.state.files.length) this.state.files = await this.deps.list();
      source = await this.deps.read(file);
    } catch (e) {
      this.deps.toast(`cannot open ${file}: ${msg(e)}`, true);
      return;
    }
    if (token !== this.seq) return;
    if (!this.state.files.includes(file)) this.state.files = [...this.state.files, file].sort();
    this.state.file = file;
    this.state.source = source;
    this.state.dirty = false;
    await this.show(source, token);
  }

  /** The text box changed: update the preview, nothing is saved. */
  async edit(source: string): Promise<void> {
    const token = ++this.seq;
    this.state.source = source;
    this.state.dirty = true;
    await this.show(source, token);
  }

  /** Write the source back into the open file. */
  async save(): Promise<boolean> {
    const { file, source } = this.state;
    if (!file) return false;
    try {
      await this.deps.save(file, source);
    } catch (e) {
      this.deps.toast(`save failed: ${msg(e)}`, true);
      return false;
    }
    if (this.state.file === file && this.state.source === source) this.state.dirty = false;
    this.deps.toast(`saved ${file}`);
    return true;
  }

  private async show(source: string, token: number): Promise<void> {
    const d = await this.deps.render(source);
    if (token === this.seq) this.state.preview = d;
  }
}

const MIN_SIDE = 200;
const HANDLE = 6; // the handle column, as in .dg-body
const STEP = 10;
const BIG_STEP = 50;
const SPLIT_KEY = "netloom.diagram.split";

/** Source width in px for a body of `total` px: both sides keep MIN_SIDE; a body too narrow for that is halved. */
export function clampSplit(px: number, total: number): number {
  if (total < 2 * MIN_SIDE) return total / 2;
  return Math.min(Math.max(px, MIN_SIDE), total - MIN_SIDE);
}

/** The new source width after a key, or null when the key does not move the split. */
export function stepSplit(px: number, total: number, key: string, shift: boolean): number | null {
  const d = shift ? BIG_STEP : STEP;
  if (key === "Home") return clampSplit(total / 2, total);
  if (key === "ArrowLeft") return clampSplit(px - d, total);
  if (key === "ArrowRight") return clampSplit(px + d, total);
  return null;
}

const DEBOUNCE_MS = 250;
let previewId = 0;

export class DiagramWorkspace implements Workspace {
  readonly id = "diagram" as const;
  readonly fileKind = null;
  file = "";
  private model: DiagramModel;
  private select: HTMLSelectElement;
  private text: HTMLTextAreaElement;
  private pane: HTMLElement;
  private saveBtn: HTMLButtonElement;
  private timer = 0;
  private body: HTMLElement;
  private split: HTMLElement;
  private frac = 0.5; // the source's share of the body

  constructor(private el: HTMLElement, private ctx: AppContext) {
    this.select = el.querySelector(".dg-file") as HTMLSelectElement;
    this.text = el.querySelector(".dg-src") as HTMLTextAreaElement;
    this.pane = el.querySelector(".dg-preview") as HTMLElement;
    this.saveBtn = el.querySelector(".dg-save") as HTMLButtonElement;
    this.model = new DiagramModel({
      list: listDiagrams,
      read: readDiagram,
      save: saveDiagram,
      // a fresh id per render: mermaid's cache is keyed by (id, source)
      render: (src) => mermaid.render(`dg-${++previewId}`, src),
      toast: (t, bad) => ctx.toast(t, bad),
    });
    this.select.addEventListener("change", () => void this.setFile(this.select.value));
    this.text.addEventListener("input", () => {
      clearTimeout(this.timer);
      this.timer = window.setTimeout(() => void this.model.edit(this.text.value).then(() => this.sync(false)), DEBOUNCE_MS);
      this.saveBtn.disabled = !this.file;
    });
    this.saveBtn.addEventListener("click", () => void this.save());
    this.body = el.querySelector(".dg-body") as HTMLElement;
    this.split = el.querySelector(".dg-split") as HTMLElement;
    this.initSplit();
    // fill only: the shell has not finished building its workspaces, so ctx.meta() must wait for show()
    this.fill();
  }

  private initSplit(): void {
    try {
      const v = Number(localStorage.getItem(SPLIT_KEY));
      if (v > 0 && v < 1) this.frac = v;
    } catch {
      // not persisted
    }
    const width = () => this.body.getBoundingClientRect().width;
    const apply = (px: number, persist: boolean) => {
      const total = width();
      if (total <= 0) return;
      this.frac = clampSplit(px, total - HANDLE) / total;
      this.showSplit(total);
      if (persist) {
        try {
          localStorage.setItem(SPLIT_KEY, String(this.frac));
        } catch {
          // not persisted
        }
      }
    };
    this.showSplit(0);
    this.split.addEventListener("pointerdown", (e) => {
      this.split.setPointerCapture(e.pointerId);
      const left = this.body.getBoundingClientRect().left;
      const move = (ev: PointerEvent) => apply(ev.clientX - left, false);
      const up = () => {
        this.split.removeEventListener("pointermove", move);
        this.split.removeEventListener("pointerup", up);
        this.split.removeEventListener("pointercancel", up);
        apply(this.frac * width(), true);
      };
      this.split.addEventListener("pointermove", move);
      this.split.addEventListener("pointerup", up);
      this.split.addEventListener("pointercancel", up);
    });
    this.split.addEventListener("dblclick", () => apply(width() / 2, true));
    this.split.addEventListener("keydown", (e) => {
      const total = width();
      const px = stepSplit(this.frac * total, total - HANDLE, e.key, e.shiftKey);
      if (px === null) return;
      e.preventDefault();
      apply(px, true);
    });
  }

  /** Put the split into the layout and the separator's ARIA values (total 0: the body is not laid out yet). */
  private showSplit(total: number): void {
    const frac = total ? clampSplit(this.frac * total, total - HANDLE) / total : this.frac;
    this.body.style.setProperty("--dg-src-w", (frac * 100) + "%");
    const min = total ? Math.min(50, (MIN_SIDE / total) * 100) : 0;
    this.split.setAttribute("aria-valuenow", String(Math.round(frac * 100)));
    this.split.setAttribute("aria-valuemin", String(Math.ceil(min)));
    this.split.setAttribute("aria-valuemax", String(Math.floor(100 - min)));
  }

  private async save(): Promise<void> {
    clearTimeout(this.timer);
    // the last keystrokes may still wait for the debounce: take the box as it is
    if (this.text.value !== this.model.state.source) await this.model.edit(this.text.value);
    await this.model.save();
    this.sync(false);
  }

  /** Fill the controls from the model; keepText leaves a box the user is typing in alone. */
  private sync(keepText = true): void {
    this.fill(keepText);
    this.ctx.meta("diagram", this.model.state.file || "no diagram", "");
  }

  private fill(keepText = true): void {
    const s = this.model.state;
    this.file = s.file;
    this.select.replaceChildren(...s.files.map((f) => new Option(f.replace(/^docs\/diagrams\//, ""), f)));
    this.select.value = s.file;
    this.select.disabled = !s.files.length;
    if (keepText || document.activeElement !== this.text) this.text.value = s.source;
    this.text.disabled = !s.file;
    this.saveBtn.disabled = !s.file;
    const empty = this.el.querySelector(".dg-empty") as HTMLElement;
    empty.hidden = !!s.files.length;
    if (s.preview) {
      this.pane.innerHTML = diagramHtml(s.preview, s.source);
      this.pane.classList.toggle("bad", "error" in s.preview);
    } else {
      this.pane.replaceChildren();
    }
  }

  show(): void {
    this.el.hidden = false;
    this.showSplit(this.body.getBoundingClientRect().width); // clamp a restored split now that the body has a width
    // an open file with unsaved text stays as it is; else re-read what is stored
    if (this.file && this.model.state.dirty) return;
    void (this.file ? this.model.open(this.file) : this.model.refresh()).then(() => this.sync());
  }

  hide(): void {
    this.el.hidden = true;
  }

  unsaved(): string | null {
    return this.model.state.dirty ? `The diagram ${this.model.state.file || ""}`.trim() : null;
  }

  async load(_keepView: boolean): Promise<void> {
    // a reload asked for by something else (an agent edit, a rewind) keeps unsaved text
    if (this.file && this.model.state.dirty) return;
    await this.model.refresh();
    this.sync();
  }

  /** Show exactly this diagram file (docs/diagrams/<name>.mmd). */
  async setFile(file: string): Promise<void> {
    if (this.model.state.dirty && file !== this.model.state.file
        && !window.confirm(`Discard the unsaved changes of ${this.model.state.file || "this diagram"}?`)) {
      this.select.value = this.model.state.file;
      return;
    }
    clearTimeout(this.timer);
    await this.model.open(file);
    this.sync();
  }

  onChanged(_ev: DocChanged): void {
    // diagram files are not part of the live document stream
  }

  key(_e: KeyboardEvent): boolean {
    return false;
  }

  find(_q: string): boolean {
    return false;
  }

  fit(): void {
    // no canvas
  }

  toScreen(_p: Pt): Pt | null {
    return null;
  }

  themeChanged(): void {
    // the preview follows the lazy loader's own theme
  }
}
