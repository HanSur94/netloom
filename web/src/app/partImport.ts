// Import part files from disk (zip packages, .kicad_sym, .kicad_mod, legacy
// .lib / .mod, 3D models): the server unpacks the file for review, this
// dialog lists what was found with previews, and only the ticked items are
// added to the project library.

import { ApiError, partArchiveCommit, partArchiveDiscard, partArchiveStage } from "../api/client";
import type { Footprint, SymbolItem } from "../api/types";
import { symbolSvg } from "../sch/symbolSvg";
import { footprintSvg } from "./fpBrowser";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

export interface StagedSymbol { name: string; file: string; pins: number; footprint: string; value: string; extends: string; exists: boolean; preview: SymbolItem | null; note?: string }
export interface StagedFootprint { name: string; file: string; pads: number; models: string[]; exists: boolean; preview: Footprint | null; note?: string }
export interface StagedModel { name: string; file: string; size: number }
export interface StagedImport { id: string; name: string; warnings: string[]; symbols: StagedSymbol[]; footprints: StagedFootprint[]; models: StagedModel[] }
export interface ImportChoice { symbols: string[]; footprints: string[]; models: string[]; overwrite: boolean }

export const IMPORT_ACCEPT = ".zip,.kicad_sym,.kicad_mod,.lib,.mod,.step,.stp,.wrl";
export const IMPORT_MAX = 24 * 1024 * 1024;

/** Everything found, ticked - except items already in the project library. */
export function defaultChoice(st: StagedImport): ImportChoice {
  return {
    symbols: st.symbols.filter((s) => !s.exists).map((s) => s.name),
    footprints: st.footprints.filter((f) => !f.exists).map((f) => f.name),
    models: st.models.map((m) => m.name),
    overwrite: false,
  };
}

/** Why the choice cannot be added yet, or "" when it can. */
export function choiceProblem(st: StagedImport, c: ImportChoice): string {
  if (!c.symbols.length && !c.footprints.length && !c.models.length) return "Tick at least one item.";
  const clash = [...st.symbols.filter((s) => s.exists && c.symbols.includes(s.name)), ...st.footprints.filter((f) => f.exists && c.footprints.includes(f.name))];
  if (clash.length && !c.overwrite) return `${clash.map((x) => x.name).join(", ")} already exist${clash.length === 1 ? "s" : ""} in the project library: tick Replace or untick ${clash.length === 1 ? "it" : "them"}.`;
  return "";
}

export const sizeLabel = (bytes: number): string => (bytes >= 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} kB`);

/** A File as base64 (no data: prefix). */
export function fileBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",")[1] ?? "");
    reader.onerror = () => reject(new Error("could not read the file"));
    reader.readAsDataURL(file);
  });
}

export interface PartImportHost {
  toast(text: string, bad?: boolean): void;
  /** Called with the lib ids that were added (the first one can be placed). */
  added(libIds: string[], footprints: string[]): void;
}

export class PartImportDialog {
  private el: HTMLElement;
  private staged: StagedImport | null = null;
  private busy = false;

  constructor(parent: HTMLElement, private host: PartImportHost) {
    this.el = document.createElement("div");
    this.el.className = "dlg-back";
    this.el.id = "part-import";
    this.el.hidden = true;
    this.el.innerHTML = `<div class="dlg pimp" role="dialog" aria-modal="true" aria-label="Import part files" tabindex="-1">
      <div class="dlg-head"><b>Import part files</b><span class="sub pi-file"></span><button class="close" data-close title="Close (Esc)">×</button></div>
      <div class="pi-body"></div>
      <div class="dlg-foot"><label><input type="checkbox" data-overwrite> Replace items that already exist</label><span class="spacer"></span>
        <span class="sub pi-note" aria-live="polite"></span><button class="btn" data-close>Cancel</button><button class="btn primary" data-apply disabled>Add to library</button></div>
    </div>`;
    parent.appendChild(this.el);
    this.el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      if (t === this.el || t.closest("[data-close]")) return void this.close(true);
      if (t.closest("[data-apply]")) void this.apply();
    });
    this.el.addEventListener("change", () => this.gate());
    this.el.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.key === "Escape") {
        e.preventDefault();
        void this.close(true);
      }
    });
  }

  get isOpen(): boolean {
    return !this.el.hidden;
  }

  /** Upload a file for review and show what it contains. */
  async open(file: File): Promise<void> {
    if (file.size > IMPORT_MAX) return this.host.toast(`${file.name} is larger than ${IMPORT_MAX / 1024 / 1024} MB`, true);
    this.staged = null;
    this.el.hidden = false;
    this.el.querySelector(".pi-file")!.textContent = file.name;
    const body = this.el.querySelector(".pi-body") as HTMLElement;
    body.innerHTML = '<p class="sub">reading the file…</p>';
    (this.el.querySelector("[data-apply]") as HTMLButtonElement).disabled = true;
    (this.el.querySelector(".dlg") as HTMLElement).focus();
    try {
      this.staged = await partArchiveStage(file.name, await fileBase64(file));
      this.render();
    } catch (err) {
      body.innerHTML = `<p class="err">${esc(err instanceof ApiError ? err.message : err instanceof Error ? err.message : err)}</p>`;
    }
  }

  private async close(discard: boolean): Promise<void> {
    this.el.hidden = true;
    const st = this.staged;
    this.staged = null;
    if (discard && st) await partArchiveDiscard(st.id).catch(() => undefined);
  }

  private render(): void {
    const st = this.staged!;
    const pick = defaultChoice(st);
    const tick = (kind: string, name: string, on: boolean) => `<input type="checkbox" data-kind="${kind}" value="${esc(name)}"${on ? " checked" : ""} aria-label="Add ${esc(name)}">`;
    const card = (kind: string, name: string, on: boolean, svg: string, lines: string[], exists: boolean) =>
      `<label class="pi-card${exists ? " exists" : ""}">${tick(kind, name, on)}<div class="pi-art">${svg}</div><div class="pi-text"><b class="mono">${esc(name)}</b>${lines.map((l) => `<span class="sub">${l}</span>`).join("")}${exists ? '<span class="warn">already in the project library</span>' : ""}</div></label>`;
    const symbols = st.symbols.map((s) =>
      card("symbols", s.name, pick.symbols.includes(s.name), s.preview ? symbolSvg(s.preview, { reference: "", value: "" }) : '<span class="sub">no preview</span>',
        [`${s.pins} pin${s.pins === 1 ? "" : "s"}${s.extends ? `, derived from ${esc(s.extends)}` : ""}`, s.footprint ? `footprint ${esc(s.footprint)}` : "no footprint named", esc(s.note ?? "")].filter(Boolean), s.exists));
    const fps = st.footprints.map((f) =>
      card("footprints", f.name, pick.footprints.includes(f.name), f.preview ? footprintSvg(f.preview) : '<span class="sub">no preview</span>',
        [`${f.pads} pad${f.pads === 1 ? "" : "s"}`, f.models.length ? `3D model ${esc(f.models[0].split(/[\\/]/).pop())}` : "no 3D model named", esc(f.note ?? "")].filter(Boolean), f.exists));
    const models = st.models.map((m) => `<label class="pi-row">${tick("models", m.name, true)}<span class="mono">${esc(m.name)}</span><span class="sub">${sizeLabel(m.size)}</span></label>`);
    const section = (title: string, n: number, html: string) => (n ? `<h3>${title} <span class="sub">${n}</span></h3><div class="pi-grid">${html}</div>` : "");
    (this.el.querySelector(".pi-body") as HTMLElement).innerHTML =
      section("Symbols", st.symbols.length, symbols.join("")) +
      section("Footprints", st.footprints.length, fps.join("")) +
      (st.models.length ? `<h3>3D models <span class="sub">${st.models.length}</span></h3><div class="pi-list">${models.join("")}</div>` : "") +
      (st.warnings.length ? `<h3>Notes</h3><ul class="pi-warn">${st.warnings.map((w) => `<li class="warn">${esc(w)}</li>`).join("")}</ul>` : "") +
      `<p class="sub">Added items go to <span class="mono">local-parts/</span> as library <span class="mono">parts</span>; a symbol is linked to its footprint, a footprint to its 3D model, when both are added.</p>`;
    (this.el.querySelector("[data-overwrite]") as HTMLInputElement).checked = false;
    this.gate();
  }

  private choice(): ImportChoice {
    const of = (kind: string) => [...this.el.querySelectorAll<HTMLInputElement>(`input[data-kind="${kind}"]:checked`)].map((i) => i.value);
    return { symbols: of("symbols"), footprints: of("footprints"), models: of("models"), overwrite: (this.el.querySelector("[data-overwrite]") as HTMLInputElement).checked };
  }

  private gate(): void {
    if (!this.staged) return;
    const problem = choiceProblem(this.staged, this.choice());
    this.el.querySelector(".pi-note")!.textContent = problem;
    (this.el.querySelector("[data-apply]") as HTMLButtonElement).disabled = !!problem || this.busy;
  }

  private async apply(): Promise<void> {
    const st = this.staged;
    if (!st || this.busy) return;
    this.busy = true;
    this.gate();
    try {
      const out = await partArchiveCommit(st.id, this.choice());
      const n = out.symbols.length + out.footprints.length + out.models.length;
      this.host.toast(`added ${n} item${n === 1 ? "" : "s"} to the project library (parts)`);
      this.staged = null;
      await this.close(false);
      this.host.added(out.lib_ids, out.footprints);
    } catch (err) {
      this.el.querySelector(".pi-note")!.textContent = err instanceof Error ? err.message : String(err);
    } finally {
      this.busy = false;
      if (this.staged) this.gate();
    }
  }
}
