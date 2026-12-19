// Symbol editor pane: pins (electrical type, graphic style), rectangles and
// polylines per unit, a pin table and the check findings. Saves into the
// project library (parts.kicad_sym).

import { ApiError, libSymbol, libSymbolCheck, libSymbols, libSymbolSave } from "../api/client";
import { DraftSlot } from "./autosave";
import type { LibFinding, Pt, SymDesc, SymPin } from "../api/types";
import { Box, esc, findingsHtml, options, toDrawing } from "./libStage";
import * as M from "./symEditModel";

export interface SymEditHost {
  toast(text: string, bad?: boolean): void;
  saved(libId: string): void;
}

type Tool = "select" | "pin" | "rect" | "poly";
const TYPES = ["input", "output", "bidirectional", "tri_state", "passive", "free", "unspecified", "power_in", "power_out", "open_collector", "open_emitter", "no_connect"];
const SHAPES = ["line", "inverted", "clock", "inverted_clock", "input_low", "clock_low", "output_low", "edge_clock_high", "non_logic"];

export class SymEditPane {
  private sym: SymDesc = M.emptySymbol();
  private original = "";              // the library name this symbol was loaded under
  private unit = 1;
  private tool: Tool = "select";
  private sel: M.SymSel = null;
  private checks: LibFinding[] = [];
  private list: { name: string; pins: number; units: number }[] = [];
  private drag: { start: Pt; base: SymDesc; box: Box; moved: boolean } | null = null;
  private draft: { kind: "rect" | "poly"; pts: Pt[] } | null = null;
  private box: Box | null = null;      // frozen while a gesture runs
  private dirty = false;
  private seq = 0;
  private timer = 0;
  private note = "";
  private draftSlot = new DraftSlot("symbol");

  /** Crash recovery: put an autosaved symbol back on the drawing, unsaved. */
  restoreDraft(data: { symbol: SymDesc; original: string }): boolean {
    if (!data?.symbol?.name) return false;
    this.sym = data.symbol;
    this.original = data.original || "";
    this.unit = 1;
    this.sel = null;
    this.dirty = true;
    this.note = "Recovered from autosave: not saved yet.";
    this.render();
    void this.check();
    return true;
  }

  constructor(private el: HTMLElement, private host: SymEditHost) {
    el.innerHTML = `
      <aside class="le-list"><h3>Project symbols</h3><ul data-list></ul>
        <label class="le-open">Open from a library<input name="open" class="mono" spellcheck="false" placeholder="Device:R" list="le-sym-hint"></label>
        <button class="btn sm" data-act="open">Open</button> <button class="btn sm" data-act="new">New symbol</button>
        <p class="hint">A part from another library is saved as a copy in the project library.</p></aside>
      <div class="le-main">
        <div class="le-bar">
          <div class="seg" role="group" aria-label="Tool">
            <button data-tool="select" title="Select and move (Esc)">Select</button>
            <button data-tool="pin" title="Add a pin (P)">Pin</button>
            <button data-tool="rect" title="Draw a rectangle: drag (B)">Rectangle</button>
            <button data-tool="poly" title="Draw a polyline: click points, double-click to finish (L)">Polyline</button>
          </div>
          <div class="seg" data-units role="group" aria-label="Unit"></div>
          <button class="btn sm" data-act="unit-add" title="Add a unit">+ unit</button>
          <button class="btn sm" data-act="unit-del" title="Remove the last unit">− unit</button>
          <span class="grow"></span>
          <label>Name <input name="name" class="mono" spellcheck="false" maxlength="80"></label>
          <button class="btn primary" data-act="save">Save</button>
        </div>
        <div class="le-stage light" data-stage tabindex="0" aria-label="Symbol drawing"></div>
        <p class="le-note hint" data-note aria-live="polite"></p>
      </div>
      <aside class="le-side">
        <h3>Pins</h3><div class="le-table" data-pins></div>
        <h3>Symbol</h3><div class="le-fields" data-fields></div>
        <h3>Checks</h3><div data-checks></div>
      </aside>`;
    const stage = this.q("[data-stage]");
    stage.addEventListener("pointerdown", (e) => this.down(e));
    stage.addEventListener("pointermove", (e) => this.move(e));
    stage.addEventListener("pointerup", (e) => this.up(e));
    stage.addEventListener("dblclick", () => this.finishPoly());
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
      this.list = (await libSymbols()).symbols;
    } catch {
      this.list = [];
    }
    this.renderList();
  }

  async open(id: string): Promise<void> {
    try {
      const got = await libSymbol(id);
      this.sym = got.symbol;
      this.original = got.local ? got.symbol.name : "";
      this.checks = got.checks;
      this.unit = 1;
      this.sel = null;
      this.dirty = !got.local;
      this.note = got.local ? "" : `Copy of ${id}: Save writes it into the project library.`;
      if (got.symbol.kept) this.note += ` ${got.symbol.kept} alternate body style part(s) are kept as they are.`;
      this.render();
    } catch (err) {
      this.host.toast(`symbol: ${err instanceof ApiError ? err.message : err}`, true);
    }
  }

  private async onClick(e: Event): Promise<void> {
    const t = e.target as HTMLElement;
    const tool = t.closest<HTMLElement>("[data-tool]")?.dataset.tool as Tool | undefined;
    if (tool) return this.setTool(tool);
    const unit = t.closest<HTMLElement>("[data-unit]")?.dataset.unit;
    if (unit) {
      this.unit = Number(unit);
      this.sel = null;
      return this.render();
    }
    const item = t.closest<HTMLElement>("[data-open]")?.dataset.open;
    if (item) return this.open(`parts:${item}`);
    const row = t.closest<HTMLElement>("tr[data-pin-row]");
    const act = t.closest<HTMLElement>("[data-act]")?.dataset.act;
    if (act === "del-pin" && row) return this.apply(M.removeSel(this.sym, { kind: "pin", index: Number(row.dataset.pinRow) }), null);
    if (row && !(t instanceof HTMLInputElement) && !(t instanceof HTMLSelectElement)) {
      this.sel = { kind: "pin", index: Number(row.dataset.pinRow) };
      return this.render();
    }
    if (act === "open") {
      const id = this.q<HTMLInputElement>("input[name=open]").value.trim();
      if (id.includes(":")) await this.open(id);
      else this.host.toast("symbol ids look like Library:Name", true);
    } else if (act === "new") {
      this.sym = M.emptySymbol();
      this.original = "";
      this.sel = null;
      this.unit = 1;
      this.note = "";
      this.apply(this.sym, null);
    } else if (act === "unit-add") this.apply(M.setUnits(this.sym, this.sym.units + 1), null);
    else if (act === "unit-del") {
      this.unit = Math.min(this.unit, Math.max(1, this.sym.units - 1));
      this.apply(M.setUnits(this.sym, this.sym.units - 1), null);
    } else if (act === "save") await this.save();
    else if (act === "del-sel") this.apply(M.removeSel(this.sym, this.sel), null);
  }

  private onChange(e: Event): void {
    const t = e.target as HTMLInputElement | HTMLSelectElement;
    const row = t.closest<HTMLElement>("tr[data-pin-row]");
    if (row && t.dataset.f) {
      const i = Number(row.dataset.pinRow);
      const f = t.dataset.f as keyof SymPin;
      const old = this.sym.pins[i];
      let patch: Partial<SymPin>;
      if (f === "x" as string) patch = { at: [Number(t.value) || 0, old.at[1]] };
      else if (f === "y" as string) patch = { at: [old.at[0], Number(t.value) || 0] };
      else if (f === "angle" || f === "length" || f === "unit") patch = { [f]: Number(t.value) || 0 };
      else if (f === "hidden") patch = { hidden: (t as HTMLInputElement).checked };
      else patch = { [f]: t.value };
      return this.apply(M.editPin(this.sym, i, patch), { kind: "pin", index: i });
    }
    if (t.name === "name") return this.apply({ ...this.sym, name: t.value.trim() }, this.sel);
    if (t.dataset.field) return this.apply({ ...this.sym, fields: { ...this.sym.fields, [t.dataset.field]: t.value } }, this.sel);
    if (t.dataset.flag === "power") return this.apply({ ...this.sym, power: (t as HTMLInputElement).checked }, this.sel);
    if (t.dataset.g && this.sel?.kind === "graphic") {
      const i = this.sel.index;
      const g = this.sym.graphics[i];
      const patch = t.dataset.g === "unit" ? { unit: Number(t.value) } : { fill: t.value };
      this.apply({ ...this.sym, graphics: this.sym.graphics.map((x, k) => (k === i ? { ...g, ...patch } : x)) }, this.sel);
    }
  }

  private setTool(tool: Tool): void {
    this.tool = tool;
    this.draft = null;
    this.render();
  }

  private key(e: KeyboardEvent): void {
    if (e.key === "Escape") {
      e.stopPropagation();
      if (this.draft) this.draft = null;
      else if (this.tool !== "select") this.tool = "select";
      else this.sel = null;
      this.render();
    } else if ((e.key === "Delete" || e.key === "Backspace") && this.sel) {
      e.preventDefault();
      e.stopPropagation();
      this.apply(M.removeSel(this.sym, this.sel), null);
    } else if (e.key === "Enter" && this.draft?.kind === "poly") this.finishPoly();
    else if (!e.metaKey && !e.ctrlKey && !e.altKey && "pblPBL".includes(e.key) && e.key.length === 1) {
      e.stopPropagation();
      this.setTool(({ p: "pin", b: "rect", l: "poly" } as Record<string, Tool>)[e.key.toLowerCase()]);
    } else if (/^[1-9]$/.test(e.key)) e.stopPropagation();          // not the workspace switch
    else if (e.key.length === 1) e.stopPropagation();
  }

  /** Library coordinates (Y up) of a pointer event. */
  private at(e: PointerEvent | MouseEvent): Pt {
    const stage = this.q("[data-stage]");
    const p = toDrawing(stage.getBoundingClientRect(), this.box ?? M.viewBox(this.sym, this.unit), e.clientX, e.clientY);
    return [p[0], -p[1]];
  }

  private down(e: PointerEvent): void {
    if (e.button !== 0) return;
    const stage = this.q("[data-stage]");
    stage.focus();
    this.box = M.viewBox(this.sym, this.unit);
    const p = this.at(e);
    if (this.tool === "pin") {
      const next = M.addPin(this.sym, p, this.unit);
      this.box = null;
      return this.apply(next, { kind: "pin", index: next.pins.length - 1 });
    }
    if (this.tool === "rect") {
      this.draft = { kind: "rect", pts: [M.snapPt(p), M.snapPt(p)] };
      stage.setPointerCapture(e.pointerId);
      return this.renderStage();
    }
    if (this.tool === "poly") {
      const q = M.snapPt(p);
      this.draft = this.draft?.kind === "poly" ? { kind: "poly", pts: [...this.draft.pts.slice(0, -1), q, q] } : { kind: "poly", pts: [q, q] };
      return this.renderStage();
    }
    const hit = (e.target as Element).closest?.("[data-pin],[data-graphic]") as HTMLElement | null;
    this.sel = hit ? (hit.dataset.pin !== undefined ? { kind: "pin", index: Number(hit.dataset.pin) } : { kind: "graphic", index: Number(hit.dataset.graphic) }) : null;
    if (this.sel) {
      this.drag = { start: p, base: this.sym, box: this.box, moved: false };
      stage.setPointerCapture(e.pointerId);
    } else this.box = null;
    this.render();
  }

  private move(e: PointerEvent): void {
    if (this.draft) {
      const p = M.snapPt(this.at(e));
      this.draft = { kind: this.draft.kind, pts: [...this.draft.pts.slice(0, -1), p] };
      return this.renderStage();
    }
    if (!this.drag) return;
    const p = this.at(e);
    const next = M.moveSel(this.drag.base, this.sel, [p[0] - this.drag.start[0], p[1] - this.drag.start[1]]);
    if (next !== this.sym) {
      this.drag.moved = true;
      this.sym = next;
      this.renderStage();
    }
  }

  private up(e: PointerEvent): void {
    const stage = this.q("[data-stage]");
    if (stage.hasPointerCapture(e.pointerId)) stage.releasePointerCapture(e.pointerId);
    if (this.draft?.kind === "rect") {
      const [a, b] = this.draft.pts;
      this.draft = null;
      this.box = null;
      const next = M.addRect(this.sym, a, b, this.unit);
      return this.apply(next, next === this.sym ? null : { kind: "graphic", index: next.graphics.length - 1 });
    }
    if (this.drag) {
      const moved = this.drag.moved;
      this.drag = null;
      this.box = null;
      if (moved) this.apply(this.sym, this.sel);
      else this.renderStage();
    }
  }

  private finishPoly(): void {
    if (this.draft?.kind !== "poly") return;
    const next = M.addPoly(this.sym, this.draft.pts, this.unit);
    this.draft = null;
    this.box = null;
    this.apply(next, next === this.sym ? null : { kind: "graphic", index: next.graphics.length - 1 });
  }

  /** The symbol changed: redraw and re-check. */
  private apply(sym: SymDesc, sel: M.SymSel): void {
    this.sym = sym;
    this.sel = sel;
    this.dirty = true;
    this.draftSlot.change(sym.name || "unnamed", () => ({
      data: { symbol: this.sym, original: this.original },
      file: "",                          // one library file holds every symbol: its mtime says nothing about this one
      summary: `${this.sym.pins?.length ?? 0} pins, not saved`,
    }));
    this.render();
    clearTimeout(this.timer);
    this.timer = window.setTimeout(() => void this.check(), 200);
  }

  private async check(): Promise<void> {
    const ticket = ++this.seq;
    try {
      const out = await libSymbolCheck(this.sym, this.unit);
      if (ticket !== this.seq) return;
      this.checks = out.checks;
      this.note = this.note.startsWith("Not saved") || this.note.startsWith("Cannot") ? "" : this.note;
    } catch (err) {
      if (ticket !== this.seq) return;
      this.checks = [];
      this.note = `Cannot check: ${err instanceof ApiError ? err.message : err}`;
    }
    this.renderStage();
    this.renderSide();
  }

  private async save(): Promise<void> {
    try {
      const out = await libSymbolSave(this.sym, this.original || undefined);
      this.original = this.sym.name;
      this.checks = out.checks;
      this.dirty = false;
      this.draftSlot.saved();
      this.note = `Saved as ${out.lib_id}.${out.checks.length ? ` ${out.checks.length} finding(s) remain.` : ""}`;
      this.host.toast(`symbol saved: ${out.lib_id}`);
      this.host.saved(out.lib_id);
      await this.refresh();
    } catch (err) {
      this.note = `Not saved: ${err instanceof ApiError ? err.message : err}`;
    }
    this.render();
  }

  private renderList(): void {
    this.q("[data-list]").innerHTML = this.list.length
      ? this.list.map((s) => `<li><button data-open="${esc(s.name)}" class="${s.name === this.original ? "sel" : ""}"><b class="mono">${esc(s.name)}</b><span>${s.pins} pin${s.pins === 1 ? "" : "s"}${s.units > 1 ? `, ${s.units} units` : ""}</span></button></li>`).join("")
      : `<li class="hint">No symbols in the project library yet.</li>`;
  }

  private renderStage(): void {
    this.q("[data-stage]").innerHTML = M.symbolEditSvg(this.sym, this.unit, this.sel, M.flaggedPins(this.checks), this.draft, this.box ?? undefined);
  }

  private renderSide(): void {
    const pins = this.sym.pins.map((p, i) => ({ p, i })).filter(({ p }) => M.inUnit(p, this.unit));
    const flagged = M.flaggedPins(this.checks);
    const unitOptions = [...Array(this.sym.units)].map((_x, k) => String(k + 1));
    this.q("[data-pins]").innerHTML = pins.length ? `<table><thead><tr><th>No.</th><th>Name</th><th>Type</th><th>Style</th><th>X</th><th>Y</th><th>Dir</th>${this.sym.units > 1 ? "<th>Unit</th>" : ""}<th></th></tr></thead><tbody>${pins.map(({ p, i }) => `
      <tr data-pin-row="${i}" class="${this.sel?.kind === "pin" && this.sel.index === i ? "sel" : ""}${flagged.has(i) ? " flag" : ""}">
        <td><input data-f="number" class="mono n" value="${esc(p.number)}" aria-label="Pin number"></td>
        <td><input data-f="name" class="mono" spellcheck="false" value="${esc(p.name)}" aria-label="Pin name"></td>
        <td><select data-f="type" aria-label="Electrical type">${options(TYPES, p.type)}</select></td>
        <td><select data-f="shape" aria-label="Graphic style">${options(SHAPES, p.shape)}</select></td>
        <td><input data-f="x" type="number" step="1.27" class="n" value="${p.at[0]}" aria-label="X"></td>
        <td><input data-f="y" type="number" step="1.27" class="n" value="${p.at[1]}" aria-label="Y"></td>
        <td><select data-f="angle" aria-label="Direction">${options(["0", "90", "180", "270"], String(p.angle), (v) => ({ "0": "→", "90": "↑", "180": "←", "270": "↓" })[v] ?? v)}</select></td>
        ${this.sym.units > 1 ? `<td><select data-f="unit" aria-label="Unit">${options(unitOptions, String(p.unit))}</select></td>` : ""}
        <td><button class="x" data-act="del-pin" title="Remove pin ${esc(p.number)}" aria-label="Remove pin ${esc(p.number)}">×</button></td>
      </tr>`).join("")}</tbody></table>` : `<p class="hint">No pins in this unit. Pick the Pin tool and click in the drawing.</p>`;
    const g = this.sel?.kind === "graphic" ? this.sym.graphics[this.sel.index] : null;
    this.q("[data-fields]").innerHTML = `
      ${["Reference", "Value", "Footprint", "Datasheet"].map((k) => `<label>${k}<input data-field="${k}" class="mono" spellcheck="false" value="${esc(this.sym.fields[k] ?? "")}"></label>`).join("")}
      <label class="chk"><input type="checkbox" data-flag="power"${this.sym.power ? " checked" : ""}> Power symbol</label>
      ${g ? `<div class="le-sel"><b>Selected ${g.locked ? `${esc(g.kind)} (kept as it is)` : g.kind === "rect" ? "rectangle" : "polyline"}</b>
        ${g.locked ? "" : `<label>Fill<select data-g="fill">${options(["none", "background", "outline"], g.fill ?? "none")}</select></label>`}
        <label>Shown in<select data-g="unit">${options(["0", ...unitOptions], String(g.unit), (v) => (v === "0" ? "all units" : `unit ${v}`))}</select></label>
        <button class="btn sm" data-act="del-sel">Delete</button></div>` : ""}`;
    this.q("[data-checks]").innerHTML = findingsHtml(this.checks, "No findings. Checks do not block saving.");
  }

  private render(): void {
    this.el.querySelectorAll<HTMLElement>("[data-tool]").forEach((b) => b.classList.toggle("sel", b.dataset.tool === this.tool));
    this.q("[data-units]").innerHTML = [...Array(this.sym.units)].map((_x, k) => `<button data-unit="${k + 1}" class="${this.unit === k + 1 ? "sel" : ""}">Unit ${String.fromCharCode(65 + (k % 26))}</button>`).join("");
    this.q<HTMLButtonElement>("[data-act=unit-del]").disabled = this.sym.units < 2;
    const name = this.q<HTMLInputElement>("input[name=name]");
    if (document.activeElement !== name) name.value = this.sym.name;
    this.q("[data-stage]").dataset.tool = this.tool;
    this.q("[data-note]").textContent = this.note || (this.tool === "pin" ? "Click to add a pin." : this.tool === "rect" ? "Drag to draw a rectangle." : this.tool === "poly" ? "Click points; double-click or Enter to finish." : this.dirty ? "Unsaved changes." : "");
    this.renderList();
    this.renderStage();
    this.renderSide();
  }
}
