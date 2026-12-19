// Footprint editor pane: pads (type, shape, fab property, zone connection),
// a package generator (chip, SOIC, BGA), pad arrays (grid with JEDEC rows,
// circular) and the check findings. Saves into the project library
// (parts.pretty).

import { ApiError, libFootprint, libFootprintArray, libFootprintCheck, libFootprintGenerate, libFootprintPackages, libFootprintPackageStock, libFootprints, libFootprintSave, type FootprintEditInfo } from "../api/client";
import { DraftSlot } from "./autosave";
import type { FpDesc, FpPad, LibFinding, Pt } from "../api/types";
import { Box, esc, findingsHtml, options, toDrawing } from "./libStage";
import * as M from "./fpEditModel";

export interface FpEditHost {
  toast(text: string, bad?: boolean): void;
  saved(libId: string): void;
}

type Tool = "select" | "pad";
const PAD_TYPES = ["smd", "thru_hole", "np_thru_hole", "connect"];
const PAD_SHAPES = ["rect", "roundrect", "circle", "oval"];
const PAD_PROPS = ["", "pad_prop_bga", "pad_prop_fiducial_glob", "pad_prop_fiducial_loc", "pad_prop_testpoint", "pad_prop_heatsink", "pad_prop_castellated"];
const PROP_LABEL: Record<string, string> = { "": "none", pad_prop_bga: "BGA pad", pad_prop_fiducial_glob: "fiducial, global", pad_prop_fiducial_loc: "fiducial, local", pad_prop_testpoint: "test point", pad_prop_heatsink: "heatsink pad", pad_prop_castellated: "castellated pad" };
const TYPE_LABEL: Record<string, string> = { smd: "SMD", thru_hole: "through-hole", np_thru_hole: "hole, not plated", connect: "edge connector" };
const ZONE = ["", "0", "1", "2", "3"];
const ZONE_LABEL: Record<string, string> = { "": "from the footprint", "0": "none", "1": "thermal relief", "2": "solid", "3": "thermal relief, through-hole only" };
const CHIPS = ["0201", "0402", "0603", "0805", "1206", "1210", "2010", "2512"];

export class FpEditPane {
  private fp: FpDesc = M.emptyFootprint();
  private original = "";              // the id this footprint was loaded from ("" = new)
  private local = false;
  private tool: Tool = "select";
  private sel: M.FpSel = null;
  private checks: LibFinding[] = [];
  private list: { name: string; pads: number }[] = [];
  private drag: { start: Pt; base: FpDesc; moved: boolean } | null = null;
  private box: Box | null = null;
  private dirty = false;
  private seq = 0;
  private timer = 0;
  private note = "";
  private panel: "" | "gen" | "array" = "";
  private draftSlot = new DraftSlot("footprint");

  /** Crash recovery: put an autosaved footprint back on the drawing, unsaved. */
  restoreDraft(data: { footprint: FpDesc; original: string; local: boolean }): boolean {
    if (!data?.footprint?.name) return false;
    this.fp = data.footprint;
    this.original = data.original || "";
    this.local = !!data.local;
    this.sel = null;
    this.dirty = true;
    this.note = "Recovered from autosave: not saved yet.";
    this.render();
    void this.check();
    return true;
  }

  constructor(private el: HTMLElement, private host: FpEditHost) {
    el.innerHTML = `
      <aside class="le-list"><h3>Project footprints</h3><ul data-list></ul>
        <label class="le-open">Open from a library<input name="open" class="mono" spellcheck="false" placeholder="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"></label>
        <button class="btn sm" data-act="open">Open</button> <button class="btn sm" data-act="new">New footprint</button>
        <p class="hint">A footprint from another library is saved as a copy in the project library.</p></aside>
      <div class="le-main">
        <div class="le-bar">
          <div class="seg" role="group" aria-label="Tool">
            <button data-tool="select" title="Select and move (Esc)">Select</button>
            <button data-tool="pad" title="Add a pad like the selected one (P)">Pad</button>
          </div>
          <button class="btn sm" data-act="gen" aria-expanded="false">Package generator…</button>
          <button class="btn sm" data-act="array" aria-expanded="false">Pad array…</button>
          <button class="btn sm" data-act="courtyard" title="Draw the courtyard around pads and body">Courtyard</button>
          <span class="grow"></span>
          <label>Name <input name="name" class="mono" spellcheck="false" maxlength="80"></label>
          <button class="btn primary" data-act="save">Save</button>
        </div>
        <div class="le-panel" data-panel hidden></div>
        <div class="le-stage dark" data-stage tabindex="0" aria-label="Footprint drawing"></div>
        <p class="le-note hint" data-note aria-live="polite"></p>
      </div>
      <aside class="le-side">
        <h3>Pad</h3><div class="le-fields" data-padbox></div>
        <h3>Pads</h3><div class="le-table" data-pads></div>
        <h3>Checks</h3><div data-checks></div>
      </aside>`;
    const stage = this.q("[data-stage]");
    stage.addEventListener("pointerdown", (e) => this.down(e));
    stage.addEventListener("pointermove", (e) => this.move(e));
    stage.addEventListener("pointerup", (e) => this.up(e));
    stage.addEventListener("keydown", (e) => this.key(e));
    el.addEventListener("click", (e) => void this.onClick(e));
    el.addEventListener("change", (e) => this.onChange(e));
    this.render();
  }

  private q<T extends HTMLElement = HTMLElement>(sel: string): T {
    return this.el.querySelector(sel) as T;
  }

  async refresh(): Promise<void> {
    try {
      this.list = (await libFootprints()).footprints;
    } catch {
      this.list = [];
    }
    this.renderList();
  }

  async open(id: string): Promise<void> {
    try {
      this.show(id, await libFootprint(id));
    } catch (err) {
      this.host.toast(`footprint: ${err instanceof ApiError ? err.message : err}`, true);
    }
  }

  /** Put a footprint opened from a library into the editor; one from another library is an unsaved copy. */
  private show(id: string, got: FootprintEditInfo): void {
    this.fp = got.footprint;
    this.local = !!got.local;
    this.original = id;
    this.checks = got.checks;
    this.sel = null;
    this.dirty = !got.local;
    this.note = got.local ? "" : `Copy of ${id}: Save writes it into the project library.`;
    if (got.footprint.kept) this.note += ` ${got.footprint.kept} shape(s) this editor does not edit are kept as they are.`;
    this.render();
  }

  private val(name: string): string {
    return (this.el.querySelector(`[data-panel] [name=${name}]`) as HTMLInputElement | HTMLSelectElement | null)?.value ?? "";
  }

  private async onClick(e: Event): Promise<void> {
    const t = e.target as HTMLElement;
    const tool = t.closest<HTMLElement>("[data-tool]")?.dataset.tool as Tool | undefined;
    if (tool) {
      this.tool = tool;
      return this.render();
    }
    const item = t.closest<HTMLElement>("[data-open]")?.dataset.open;
    if (item) return this.open(`parts:${item}`);
    const act = t.closest<HTMLElement>("[data-act]")?.dataset.act;
    const row = t.closest<HTMLElement>("tr[data-pad-row]");
    if (act === "del-pad" && row) return this.apply(M.removeSel(this.fp, { kind: "pad", index: Number(row.dataset.padRow) }), null);
    if (row) {
      this.sel = { kind: "pad", index: Number(row.dataset.padRow) };
      return this.render();
    }
    if (act === "open") {
      const id = this.q<HTMLInputElement>("input[name=open]").value.trim();
      if (id.includes(":")) await this.open(id);
      else this.host.toast("footprint ids look like Library:Name", true);
    } else if (act === "new") {
      this.fp = M.emptyFootprint();
      this.original = "";
      this.local = false;
      this.note = "";
      this.apply(this.fp, null);
    } else if (act === "gen" || act === "array") {
      this.panel = this.panel === act ? "" : act;
      this.picker.cancel();
      this.render();
      if (this.panel === "gen" && this.panelState.kind === "package") void this.picker.load();
    } else if (act === "courtyard") this.apply(M.withCourtyard(this.fp), this.sel);
    else if (act === "save") await this.save();
    else if (act === "del-sel") this.apply(M.removeSel(this.fp, this.sel), null);
    else if (act === "run-gen") await this.generate();
    else if (act === "use-stock") await this.useStock();
    else if (act === "run-array") await this.array();
  }

  /** Load the KiCad stock footprint of the picked package, as "Open from a library" would. */
  private async useStock(): Promise<void> {
    const id = this.picker.stock;
    if (!id || this.stockBusy) return;
    this.stockBusy = true;
    this.renderPanel();
    try {
      const got = await libFootprint(id);
      this.panel = "";
      this.picker.cancel();
      this.show(id, got);
    } catch (err) {
      this.note = `Not loaded: ${err instanceof ApiError ? err.message : err}`;
      this.renderNote();
    } finally {
      this.stockBusy = false;
      if (this.panel === "gen") this.renderPanel();
    }
  }

  private async generate(): Promise<void> {
    const kind = this.val("kind");
    const body: Record<string, unknown> = { kind };
    if (kind === "package") {
      if (this.picker.status !== "ready" || !this.picker.picked || this.stockBusy) return;
      body.name = this.picker.picked;
    } else if (kind === "chip") body.size = this.val("size");
    else if (kind === "soic") Object.assign(body, { pins: Number(this.val("pins")), wide: this.val("wide") === "wide" });
    else Object.assign(body, { rows: Number(this.val("rows")), cols: Number(this.val("cols")), pitch: Number(this.val("pitch")), ...(this.val("ball") ? { ball: Number(this.val("ball")) } : {}) });
    try {
      const got = await libFootprintGenerate(body);
      this.fp = got.footprint;
      this.original = "";
      this.local = false;
      this.checks = got.checks;
      this.sel = null;
      this.dirty = true;
      this.panel = "";
      this.picker.cancel();
      this.note = `Generated ${got.footprint.name}: ${got.footprint.pads.length} pads. Save writes it into the project library.`;
      this.render();
    } catch (err) {
      this.note = `Not generated: ${err instanceof ApiError ? err.message : err}`;
      this.renderNote();
    }
  }

  private async array(): Promise<void> {
    const tpl = this.sel?.kind === "pad" ? this.fp.pads[this.sel.index] : M.defaultPad("1", [0, 0]);
    const req = M.arrayRequest({
      kind: this.val("akind"), rows: this.val("rows"), cols: this.val("cols"), pitch_x: this.val("pitch_x"), pitch_y: this.val("pitch_y"),
      numbering: this.val("numbering"), count: this.val("count"), radius: this.val("radius"), start_angle: this.val("start_angle"),
      rotate: (this.el.querySelector("[data-panel] [name=rotate]") as HTMLInputElement | null)?.checked ?? false,
    }, tpl);
    if (typeof req === "string") {
      this.note = req;
      return this.renderNote();
    }
    try {
      const { pads } = await libFootprintArray(req);
      const replace = this.sel?.kind === "pad" && (this.el.querySelector("[data-panel] [name=replace]") as HTMLInputElement | null)?.checked ? this.sel.index : null;
      this.panel = "";
      this.note = `${pads.length} pads added.`;
      this.apply(M.addArray(this.fp, pads, replace), null, true);
    } catch (err) {
      this.note = `No array: ${err instanceof ApiError ? err.message : err}`;
      this.renderNote();
    }
  }

  private onChange(e: Event): void {
    const t = e.target as HTMLInputElement | HTMLSelectElement;
    if (t.closest("[data-panel]")) {
      if (t.name === "kind" || t.name === "akind") {
        this.panelState[t.name] = t.value;
        if (t.name === "kind") this.picker.cancel();
        this.renderPanel();
        if (t.name === "kind" && t.value === "package") void this.picker.load();
      } else if (t.name === "pkg") this.picker.pick(t.value);
      return;
    }
    if (t.name === "name") return this.apply({ ...this.fp, name: t.value.trim() }, this.sel);
    const f = t.dataset.p;
    if (!f || this.sel?.kind !== "pad") return;
    const i = this.sel.index;
    const old = this.fp.pads[i];
    const n = Number(t.value);
    let patch: Partial<FpPad>;
    if (f === "x") patch = { at: [n || 0, old.at[1]] };
    else if (f === "y") patch = { at: [old.at[0], n || 0] };
    else if (f === "w") patch = n > 0 ? { size: [n, old.shape === "circle" ? n : old.size[1]] } : {};
    else if (f === "h") patch = n > 0 ? { size: [old.size[0], n] } : {};
    else if (f === "angle") patch = { angle: n || 0 };
    else if (f === "drill") patch = n > 0 ? { drill: n } : {};
    else if (f === "rratio") patch = { rratio: Math.max(0, Math.min(0.5, n || 0)) };
    else if (f === "zone_connect") patch = { zone_connect: t.value === "" ? null : n };
    else if (f === "layers") patch = { layers: t.value.split(/[\s,]+/).filter(Boolean) };
    else if (f === "shape") patch = { shape: t.value, ...(t.value === "circle" ? { size: [old.size[0], old.size[0]] as Pt } : {}) };
    else patch = { [f]: t.value };
    this.apply(M.editPad(this.fp, i, patch), this.sel);
  }

  private key(e: KeyboardEvent): void {
    if (e.key === "Escape") {
      e.stopPropagation();
      if (this.tool !== "select") this.tool = "select";
      else this.sel = null;
      this.render();
    } else if ((e.key === "Delete" || e.key === "Backspace") && this.sel) {
      e.preventDefault();
      e.stopPropagation();
      this.apply(M.removeSel(this.fp, this.sel), null);
    } else if (e.key === "p" || e.key === "P") {
      e.stopPropagation();
      this.tool = "pad";
      this.render();
    } else if (e.key.startsWith("Arrow") && this.sel) {
      e.preventDefault();
      e.stopPropagation();
      const step = e.shiftKey ? 1 : 0.1;
      const d: Pt = e.key === "ArrowLeft" ? [-step, 0] : e.key === "ArrowRight" ? [step, 0] : e.key === "ArrowUp" ? [0, -step] : [0, step];
      this.apply(M.moveSel(this.fp, this.sel, d), this.sel);
    } else if (e.key.length === 1 && !e.metaKey && !e.ctrlKey) e.stopPropagation();
  }

  private at(e: PointerEvent): Pt {
    return toDrawing(this.q("[data-stage]").getBoundingClientRect(), this.box ?? M.viewBox(this.fp), e.clientX, e.clientY);
  }

  private down(e: PointerEvent): void {
    if (e.button !== 0) return;
    const stage = this.q("[data-stage]");
    stage.focus();
    this.box = M.viewBox(this.fp);
    const p = this.at(e);
    if (this.tool === "pad") {
      const like = this.sel?.kind === "pad" ? this.fp.pads[this.sel.index] : undefined;
      const next = M.addPad(this.fp, p, like);
      this.box = null;
      return this.apply(next, { kind: "pad", index: next.pads.length - 1 });
    }
    const hit = (e.target as Element).closest?.("[data-pad],[data-graphic]") as HTMLElement | null;
    this.sel = hit ? (hit.dataset.pad !== undefined ? { kind: "pad", index: Number(hit.dataset.pad) } : { kind: "graphic", index: Number(hit.dataset.graphic) }) : null;
    if (this.sel) {
      this.drag = { start: p, base: this.fp, moved: false };
      stage.setPointerCapture(e.pointerId);
    } else this.box = null;
    this.render();
  }

  private move(e: PointerEvent): void {
    if (!this.drag) return;
    const p = this.at(e);
    const next = M.moveSel(this.drag.base, this.sel, [p[0] - this.drag.start[0], p[1] - this.drag.start[1]]);
    if (next !== this.fp) {
      this.drag.moved = true;
      this.fp = next;
      this.renderStage();
    }
  }

  private up(e: PointerEvent): void {
    const stage = this.q("[data-stage]");
    if (stage.hasPointerCapture(e.pointerId)) stage.releasePointerCapture(e.pointerId);
    if (!this.drag) return;
    const moved = this.drag.moved;
    this.drag = null;
    this.box = null;
    if (moved) this.apply(this.fp, this.sel);
    else this.renderStage();
  }

  private apply(fp: FpDesc, sel: M.FpSel, keepNote = false): void {
    this.fp = fp;
    this.sel = sel;
    this.dirty = true;
    this.draftSlot.change(fp.name || "unnamed", () => ({
      data: { footprint: this.fp, original: this.original, local: this.local },
      file: this.local ? `local-parts/parts.pretty/${this.fp.name}.kicad_mod` : "",
      summary: `${this.fp.pads?.length ?? 0} pads, not saved`,
    }));
    if (!keepNote) this.note = "";
    this.render();
    clearTimeout(this.timer);
    this.timer = window.setTimeout(() => void this.check(), 200);
  }

  private async check(): Promise<void> {
    const ticket = ++this.seq;
    try {
      const out = await libFootprintCheck(this.fp, this.original || undefined);
      if (ticket !== this.seq) return;
      this.checks = out.checks;
    } catch (err) {
      if (ticket !== this.seq) return;
      this.checks = [];
      this.note = `Cannot check: ${err instanceof ApiError ? err.message : err}`;
    }
    this.renderStage();
    this.renderSide();
    this.renderNote();
  }

  private async save(): Promise<void> {
    try {
      const same = this.local && this.original === `parts:${this.fp.name}`;
      const out = await libFootprintSave(this.fp, this.original || undefined, same);
      this.original = out.lib_id;
      this.local = true;
      this.checks = out.checks;
      this.dirty = false;
      this.draftSlot.saved();
      this.note = `Saved as ${out.lib_id}.${out.checks.length ? ` ${out.checks.length} finding(s) remain.` : ""}`;
      this.host.toast(`footprint saved: ${out.lib_id}`);
      this.host.saved(out.lib_id);
      await this.refresh();
    } catch (err) {
      this.note = `Not saved: ${err instanceof ApiError ? err.message : err}`;
    }
    this.render();
  }

  private panelState: Record<string, string> = { kind: "soic", akind: "grid" };
  private stockBusy = false;
  private picker = new M.PackagePicker({
    packages: async () => (await libFootprintPackages()).packages,
    stock: async (name) => (await libFootprintPackageStock(name)).lib_id,
  }, () => this.packageChanged());

  /** The picker has news (names, a pick, a stock reply): redraw the strip, keep the focus, report a failed names fetch. */
  private packageChanged(): void {
    if (this.panel !== "gen" || this.panelState.kind !== "package") return;
    const focus = (document.activeElement as HTMLElement | null)?.closest("[data-panel]") ? (document.activeElement as HTMLInputElement).name : "";
    this.renderPanel();
    if (focus) this.el.querySelector<HTMLElement>(`[data-panel] [name=${focus}]`)?.focus();
    if (this.picker.status === "failed") {
      this.note = `Package list not loaded: ${this.picker.error}`;
      this.renderNote();
    }
  }

  /** The Package kind's fields: the name picker, Generate, the stock button and its hint. */
  private packageStrip(): string {
    const p = this.picker;
    const waiting = p.status !== "ready" || !p.picked;
    const names = p.status === "ready" ? `<select name="pkg" class="mono">${options(p.names, p.picked)}</select>`
      : `<select name="pkg" class="mono" disabled><option>${p.status === "failed" ? "No names" : "Loading…"}</option></select>`;
    const genBusy = waiting || this.stockBusy;
    const title = waiting ? (p.status === "failed" ? "No package list" : "Waiting for the package list") : "";
    return `<label>Name${names}</label>
      <button class="btn primary sm${genBusy ? " busy" : ""}" data-act="run-gen"${genBusy ? ` aria-disabled="true"` : ""}${title ? ` title="${title}"` : ""}>Generate</button>
      ${p.stock ? `<button class="btn sm${this.stockBusy ? " busy" : ""}" data-act="use-stock" title="${this.stockBusy ? "Loading KiCad's footprint" : esc(p.stock)}"${this.stockBusy ? ` aria-disabled="true"` : ""}>Use KiCad's footprint</button>` : ""}
      <span class="hint">Replaces the footprint in the editor.${p.stock ? ` KiCad's match: <span class="mono">${esc(p.stock)}</span>` : ""}</span>`;
  }

  private renderPanel(): void {
    const el = this.q("[data-panel]");
    el.hidden = !this.panel;
    this.el.querySelectorAll<HTMLElement>("[data-act=gen],[data-act=array]").forEach((b) => b.setAttribute("aria-expanded", String(b.dataset.act === this.panel)));
    if (this.panel === "gen") {
      const kind = this.panelState.kind;
      el.innerHTML = `<b>Package generator</b>
        <label>Package<select name="kind">${options(Object.keys(M.GEN_KINDS), kind, (v) => M.GEN_KINDS[v])}</select></label>
        ${kind === "package" ? this.packageStrip() : kind === "chip" ? `<label>Size<select name="size">${options(CHIPS, "0603")}</select></label>`
          : kind === "soic" ? `<label>Pins<input name="pins" type="number" min="4" max="48" step="2" value="8"></label>
             <label>Body<select name="wide">${options(["narrow", "wide"], "narrow", (v) => (v === "wide" ? "wide, 7.5 mm" : "narrow, 3.9 mm"))}</select></label>`
          : `<label>Rows<input name="rows" type="number" min="1" max="50" value="8"></label>
             <label>Columns<input name="cols" type="number" min="1" max="50" value="8"></label>
             <label>Pitch (mm)<input name="pitch" type="number" min="0.2" step="0.05" value="0.8"></label>
             <label>Pad diameter (mm)<input name="ball" type="number" min="0.05" step="0.05" placeholder="half the pitch"></label>`}
        ${kind === "package" ? "" : `<button class="btn primary sm" data-act="run-gen">Generate</button>
        <span class="hint">Replaces the footprint in the editor.</span>`}`;
    } else if (this.panel === "array") {
      const kind = this.panelState.akind;
      el.innerHTML = `<b>Pad array</b>
        <label>Pattern<select name="akind">${options(["grid", "circular"], kind)}</select></label>
        ${kind === "grid" ? `<label>Rows<input name="rows" type="number" min="1" max="50" value="4"></label>
             <label>Columns<input name="cols" type="number" min="1" max="50" value="4"></label>
             <label>Pitch X (mm)<input name="pitch_x" type="number" min="0.05" step="0.05" value="1"></label>
             <label>Pitch Y (mm)<input name="pitch_y" type="number" min="0.05" step="0.05" placeholder="as X"></label>
             <label>Numbers<select name="numbering">${options(["numeric", "jedec"], "jedec", (v) => (v === "jedec" ? "A1, A2 … (JEDEC rows)" : "1, 2, 3 …"))}</select></label>`
          : `<label>Pads<input name="count" type="number" min="1" max="360" value="8"></label>
             <label>Radius (mm)<input name="radius" type="number" min="0.05" step="0.05" value="3"></label>
             <label>Start angle (°)<input name="start_angle" type="number" step="5" value="0"></label>
             <label class="chk"><input name="rotate" type="checkbox" checked> Turn pads with the circle</label>`}
        ${this.sel?.kind === "pad" ? `<label class="chk"><input name="replace" type="checkbox" checked> Replace the selected pad</label>` : ""}
        <button class="btn primary sm" data-act="run-array">Add pads</button>
        <span class="hint">${this.sel?.kind === "pad" ? "Each pad is shaped like the selected one." : "Select a pad first to copy its shape; otherwise a 1 mm SMD pad is used."}</span>`;
    } else el.innerHTML = "";
  }

  private renderList(): void {
    this.q("[data-list]").innerHTML = this.list.length
      ? this.list.map((s) => `<li><button data-open="${esc(s.name)}" class="${this.original === `parts:${s.name}` ? "sel" : ""}"><b class="mono">${esc(s.name)}</b><span>${s.pads} pad${s.pads === 1 ? "" : "s"}</span></button></li>`).join("")
      : `<li class="hint">No footprints in the project library yet.</li>`;
  }

  private renderStage(): void {
    this.q("[data-stage]").innerHTML = M.footprintEditSvg(this.fp, this.sel, M.flaggedPads(this.checks), M.FP_COLORS, this.box ?? undefined);
  }

  private renderNote(): void {
    this.q("[data-note]").textContent = this.note || (this.tool === "pad" ? "Click to add a pad." : this.dirty ? "Unsaved changes." : "");
  }

  private renderSide(): void {
    const p = this.sel?.kind === "pad" ? this.fp.pads[this.sel.index] : null;
    const num = (f: string, v: number | null, label: string, step = "0.05") => `<label>${label}<input data-p="${f}" type="number" step="${step}" value="${v ?? ""}"></label>`;
    const holed = p ? p.type === "thru_hole" || p.type === "np_thru_hole" : false;
    this.q("[data-padbox]").innerHTML = p ? `
      <label>Number<input data-p="number" class="mono" value="${esc(p.number)}"></label>
      <label>Type<select data-p="type">${options(PAD_TYPES, p.type, (v) => TYPE_LABEL[v] ?? v)}</select></label>
      <label>Shape<select data-p="shape">${options(PAD_SHAPES, p.shape, (v) => ({ rect: "rectangle", roundrect: "rounded rectangle", circle: "circle", oval: "oval" })[v] ?? v)}</select></label>
      <div class="pair">${num("x", p.at[0], "X (mm)")}${num("y", p.at[1], "Y (mm)")}</div>
      <div class="pair">${num("w", p.size[0], p.shape === "circle" ? "Diameter (mm)" : "Width (mm)")}${p.shape === "circle" ? "" : num("h", p.size[1], "Height (mm)")}</div>
      <div class="pair">${num("angle", p.angle, "Rotation (°)", "45")}${holed ? num("drill", p.drill, "Drill (mm)") : ""}${p.shape === "roundrect" ? num("rratio", p.rratio, "Corner ratio", "0.05") : ""}</div>
      <label>Fabrication property<select data-p="property">${options(PAD_PROPS, p.property, (v) => PROP_LABEL[v] ?? v)}</select></label>
      <label>Zone connection<select data-p="zone_connect">${options(ZONE, p.zone_connect === null ? "" : String(p.zone_connect), (v) => ZONE_LABEL[v] ?? v)}</select></label>
      <label>Layers<input data-p="layers" class="mono" spellcheck="false" value="${esc(p.layers.join(" "))}"></label>
      <button class="btn sm" data-act="del-sel">Delete pad</button>`
      : this.sel?.kind === "graphic" ? `<p class="hint">A ${esc(this.fp.graphics[this.sel.index]?.kind)} on ${esc(this.fp.graphics[this.sel.index]?.layer)}. Drag to move it.</p><button class="btn sm" data-act="del-sel">Delete shape</button>`
      : `<p class="hint">Select a pad to edit it. The Pad tool adds one like the selected pad.</p>`;
    const flagged = M.flaggedPads(this.checks);
    const many = this.fp.pads.length > 200;
    this.q("[data-pads]").innerHTML = this.fp.pads.length ? `<table><thead><tr><th>No.</th><th>Type</th><th>X</th><th>Y</th><th>Size</th><th></th></tr></thead><tbody>${this.fp.pads.slice(0, 200).map((pad, i) => `
      <tr data-pad-row="${i}" class="${this.sel?.kind === "pad" && this.sel.index === i ? "sel" : ""}${flagged.has(i) ? " flag" : ""}">
        <td class="mono">${esc(pad.number || "–")}</td><td>${esc(TYPE_LABEL[pad.type] ?? pad.type)}</td><td class="n">${pad.at[0]}</td><td class="n">${pad.at[1]}</td><td class="n">${pad.size[0]}×${pad.size[1]}</td>
        <td><button class="x" data-act="del-pad" title="Remove pad ${esc(pad.number)}" aria-label="Remove pad ${esc(pad.number)}">×</button></td></tr>`).join("")}</tbody></table>${many ? `<p class="hint">Showing the first 200 of ${this.fp.pads.length} pads.</p>` : ""}`
      : `<p class="hint">No pads yet. Use the Pad tool, the package generator or a pad array.</p>`;
    this.q("[data-checks]").innerHTML = findingsHtml(this.checks, "No findings. Checks do not block saving.");
  }

  private render(): void {
    this.el.querySelectorAll<HTMLElement>("[data-tool]").forEach((b) => b.classList.toggle("sel", b.dataset.tool === this.tool));
    const name = this.q<HTMLInputElement>("input[name=name]");
    if (document.activeElement !== name) name.value = this.fp.name;
    this.q("[data-stage]").dataset.tool = this.tool;
    this.renderPanel();
    this.renderNote();
    this.renderList();
    this.renderStage();
    this.renderSide();
  }
}
