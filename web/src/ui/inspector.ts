// Right-hand inspector for the current selection. Pure DOM rendering from
// the document; links call back into the editor (highlight net, select ref).

import type { Command } from "../api/client";
import type { Net, Pt, SchDocument, SymbolItem } from "../api/types";
import type { Hit } from "../sch/scene";
import { displayText } from "../core/text";

export interface InspectorActions {
  highlightNet(id: number): void;
  focusRef(ref: string): void;
  openSheet(file: string): void;
  resetFields(uuids: string[]): void;
  close(): void;
  /** Edits from the panel (field values, reference, flags, bulk actions). */
  commit(cmds: Command[], label: string): void;
  /** Pivot for rotating / mirroring the current multi-selection. */
  center(): Pt | null;
  /** Footprint browser for this symbol (writes its Footprint field). */
  browseFootprint?(sym: SymbolItem): void;
  /** Cross-probe: select these parts on the board and switch to it. */
  showInBoard?(refs: string[]): void;
  /** Open the part's datasheet in an app tab (key: LCSC / MPN / link; label for the tab; url: the original). */
  datasheet?(key: string, label: string, url: string): void;
}

const MANDATORY = ["Reference", "Value", "Footprint", "Datasheet"];
const FLAGS: [string, string][] = [["dnp", "Do not populate"], ["in_bom", "In BOM"], ["on_board", "On board"], ["exclude_from_sim", "Exclude from simulation"]];

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

/** Symbols whose reference / value were left behind by an earlier move
 * (the server compares them with the library placement). */
export function detachedTexts(doc: SchDocument): SymbolItem[] {
  return doc.symbols.filter((s) => s.detached);
}

/** Fields carried over a repaint while focused, with the value the document held then. */
const carried = new WeakMap<HTMLElement, string>();
let swapping = false;

export class Inspector {
  private doc: SchDocument | null = null;
  private sym: SymbolItem | null = null;
  private multi: string[] = [];

  constructor(private el: HTMLElement, private actions: InspectorActions) {
    el.addEventListener("change", (e) => this.edited(e.target as HTMLInputElement));
    el.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && (e.target as HTMLElement).tagName === "INPUT") (e.target as HTMLInputElement).blur();
    });
    el.addEventListener("click", (e) => {
      const b = (e.target as HTMLElement).closest<HTMLElement>("[data-bulk],[data-add-field],[data-remove-field],[data-browse-fp],[data-show-board],[data-datasheet]");
      if (b) {
        this.button(b);
        return;
      }
      const t = (e.target as HTMLElement).closest<HTMLElement>("[data-net],[data-ref],[data-sheet],[data-close],[data-reset]");
      if (!t) return;
      if (t.dataset.reset !== undefined) actions.resetFields(t.dataset.reset.split(","));
      else if (t.dataset.net !== undefined) actions.highlightNet(Number(t.dataset.net));
      else if (t.dataset.ref !== undefined) actions.focusRef(t.dataset.ref);
      else if (t.dataset.sheet !== undefined) actions.openSheet(t.dataset.sheet);
      else actions.close();
    });
  }

  /** Several items selected: a summary and the bulk actions. */
  showMulti(doc: SchDocument, uuids: string[]): void {
    this.doc = doc;
    this.multi = uuids;
    this.sym = null;
    this.el.hidden = false;
    const syms = doc.symbols.filter((s) => uuids.includes(s.uuid));
    const kinds: [string, number][] = [
      ["parts", syms.filter((s) => !s.power).length], ["power", syms.filter((s) => s.power).length],
      ["wires", doc.wires.filter((w) => uuids.includes(w.uuid)).length], ["labels", doc.labels.filter((l) => uuids.includes(l.uuid)).length],
      ["junctions", doc.junctions.filter((j) => uuids.includes(j.uuid)).length],
    ];
    this.el.innerHTML = `<button class="close" data-close title="Clear (Esc)">×</button><h2>${uuids.length} items</h2>
      <div class="sub">${kinds.filter(([, n]) => n).map(([k, n]) => `${n} ${k}`).join(", ")}</div>
      <div class="actions">
        <button class="btn" data-bulk="rotate" title="R">Rotate</button><button class="btn" data-bulk="mirror-y" title="Y">Mirror ↔</button>
        <button class="btn" data-bulk="mirror-x" title="X">Mirror ↕</button><button class="btn" data-bulk="duplicate" title="⌘D">Duplicate</button>
        <button class="btn" data-bulk="delete" title="⌫">Delete</button>
        ${syms.filter((s) => !s.power).length > 1 ? '<button class="btn" data-browse-fp title="Choose one footprint for the selected parts">Footprint…</button>' : ""}</div>
      <div class="sub hint">Drag any selected item to move them all. ⌘C / ⌘V copy and paste (also into another sheet).</div>
      ${syms.length ? `<h3>Parts</h3><table class="pins">${syms.filter((s) => !s.power).map((s) => `<tr><td><a class="link" data-ref="${esc(s.ref)}">${esc(s.ref)}</a></td><td>${esc(s.value)}</td></tr>`).join("")}</table>` : ""}`;
  }

  private button(b: HTMLElement): void {
    const a = this.actions;
    if (b.dataset.datasheet !== undefined) {
      const f = (name: string) => this.sym?.fields.find((x) => x.name === name)?.text || "";
      const url = b.dataset.datasheet;
      a.datasheet?.(f("LCSC") || f("MPN") || url, f("MPN") || f("Value"), url);
      return;
    }
    if (b.dataset.bulk) {
      const uuids = this.multi;
      const center = a.center();
      const n = `${uuids.length} items`;
      const cmd: Record<string, Command> = {
        rotate: { op: "rotate-items", uuids, center, angle: 90 },
        "mirror-x": { op: "mirror-items", uuids, center, axis: "x" },
        "mirror-y": { op: "mirror-items", uuids, center, axis: "y" },
        duplicate: { op: "duplicate", uuids, dx: 5.08, dy: 5.08 },
        delete: { op: "delete", uuids },
      };
      a.commit([cmd[b.dataset.bulk]], `${b.dataset.bulk.replace("-", " ")} ${n}`);
      return;
    }
    if (b.dataset.showBoard !== undefined) {
      a.showInBoard?.(b.dataset.showBoard.split(",").filter(Boolean));
      return;
    }
    if (b.dataset.browseFp !== undefined && !this.sym && this.doc) {
      // several parts selected: the browser lists them under "Assign to"
      const first = this.doc.symbols.find((x) => this.multi.includes(x.uuid) && !x.power);
      if (first) a.browseFootprint?.(first);
      return;
    }
    const sym = this.sym;
    if (!sym) return;
    if (b.dataset.browseFp !== undefined) {
      a.browseFootprint?.(sym);
    } else if (b.dataset.removeField) {
      a.commit([{ op: "set-fields", uuid: sym.uuid, fields: { [b.dataset.removeField]: null } }], `${sym.ref}: removed ${b.dataset.removeField}`);
    } else if (b.dataset.addField !== undefined) {
      const name = (this.el.querySelector(".new-field-name") as HTMLInputElement).value.trim();
      const value = (this.el.querySelector(".new-field-value") as HTMLInputElement).value;
      if (name) a.commit([{ op: "set-fields", uuid: sym.uuid, fields: { [name]: value } }], `${sym.ref}: added ${name}`);
    }
  }

  private edited(t: HTMLInputElement | HTMLSelectElement): void {
    const a = this.actions;
    if (t.dataset.noteText) {
      a.commit([{ op: "set-text", uuid: t.dataset.noteText, text: t.value }], "text edited");
      return;
    }
    if (t.dataset.titleField) {
      a.commit([{ op: "set-page", title: { [t.dataset.titleField]: t.value } }], "title block edited");
      return;
    }
    if (t.dataset.pageSize !== undefined || t.dataset.pagePortrait !== undefined || t.dataset.pageWidth !== undefined || t.dataset.pageHeight !== undefined) {
      const doc = this.doc;
      if (!doc) return;
      const size = (this.el.querySelector("[data-page-size]") as HTMLSelectElement).value;
      const portrait = (this.el.querySelector("[data-page-portrait]") as HTMLInputElement).checked;
      const width = (this.el.querySelector("[data-page-width]") as HTMLInputElement).valueAsNumber || doc.paper.w;
      const height = (this.el.querySelector("[data-page-height]") as HTMLInputElement).valueAsNumber || doc.paper.h;
      a.commit([{ op: "set-page", paper: { size, portrait, width, height } }], "page settings changed");
      return;
    }
    const sym = this.sym;
    if (!sym) return;
    if (t.dataset.edit === "reference") {
      const ref = t.value.trim();
      if (ref && ref !== sym.ref) a.commit([{ op: "set-props", uuid: sym.uuid, reference: ref }], `${sym.ref} → ${ref}`);
    } else if (t.dataset.field) {
      const cur = sym.fields.find((f) => f.name === t.dataset.field)?.text ?? "";
      if (t.value !== cur) a.commit([{ op: "set-fields", uuid: sym.uuid, fields: { [t.dataset.field]: t.value } }], `${sym.ref}: ${t.dataset.field}`);
    } else if (t.dataset.flag) {
      const checked = (t as HTMLInputElement).checked;
      a.commit([{ op: "set-props", uuid: sym.uuid, flags: { [t.dataset.flag]: checked } }], `${sym.ref}: ${t.dataset.flag} ${checked ? "on" : "off"}`);
    }
  }

  show(doc: SchDocument | null, hit: Hit | null): void {
    this.doc = doc;
    this.multi = [];
    this.sym = hit?.sym ?? null;
    this.el.hidden = false;
    if (!doc) {
      this.el.innerHTML = '<div class="sub">loading…</div>';
      return;
    }
    if (!hit) {
      this.render(this.summary(doc));
      return;
    }
    const html = hit.sym ? this.symbol(doc, hit.sym, hit.pin) : this.other(doc, hit);
    this.render(`<button class="close" data-close title="Close (Esc)">×</button>${html}`);
    this.el.hidden = false;
  }

  /** Replace the panel, but keep a field the user is typing in — its node,
   *  so the value, caret and pending change survive an edit landing (their
   *  own or an agent's) while they type. */
  private render(html: string): void {
    const f = document.activeElement;
    const typing = (f instanceof HTMLInputElement && f.type !== "checkbox") || f instanceof HTMLTextAreaElement ? f : null;
    const key = typing && this.el.contains(typing) ? [...typing.attributes].find((x) => x.name.startsWith("data-")) : undefined;
    const caret = typing ? [typing.selectionStart, typing.selectionEnd] : null;
    let stored = "";
    swapping = true; // Chrome blurs the field as it is taken out: that is not the user leaving it
    try {
      this.el.innerHTML = html;
      if (!typing || !key) return;
      const twin = this.el.querySelector(`[${key.name}="${CSS.escape(key.value)}"]`);
      if (!twin) return;
      stored = (twin as HTMLInputElement).value ?? ""; // what the document holds now
      twin.replaceWith(typing);
      typing.focus();
      if (caret && caret[0] !== null) typing.setSelectionRange(caret[0], caret[1]);
    } finally {
      swapping = false;
    }
    // Taken out and focused again, the field counts as untouched in WebKit: leaving it would
    // send nothing and the typed text would stay there unsaved. Send it then, unless the
    // browser does (Chrome still does) or the text is what the document already holds.
    const watched = carried.has(typing);
    carried.set(typing, stored);
    if (watched) return;
    let sent = false;
    const onChange = () => (sent = true);
    typing.addEventListener("change", onChange);
    const onBlur = () => {
      if (swapping) return;
      typing.removeEventListener("change", onChange);
      typing.removeEventListener("blur", onBlur);
      const holds = carried.get(typing);
      carried.delete(typing);
      if (!sent && typing.isConnected && typing.value !== holds) typing.dispatchEvent(new Event("change", { bubbles: true }));
    };
    typing.addEventListener("blur", onBlur);
  }

  /** Nothing selected: the sheet at a glance, parts clickable. */
  private summary(doc: SchDocument): string {
    const parts = doc.symbols.filter((s) => !s.power).sort((a, b) => a.ref.localeCompare(b.ref, undefined, { numeric: true }));
    const nets = doc.nets.filter((n) => n.pins.some(([r]) => !r.startsWith("#")));
    const lost = detachedTexts(doc);
    return `<h2>${esc(doc.file.split("/").pop())}</h2><div class="sub">${parts.length} parts, ${nets.length} nets, ${doc.wires.length} wires</div>
      <div class="sub hint">Click a part, pin or wire to inspect it.</div>
      ${lost.length ? `<div class="warn">Texts far from their part: ${lost.map((s) => esc(s.ref)).join(", ")}</div>
        <div class="actions"><button class="btn" data-reset="${lost.map((s) => esc(s.uuid)).join(",")}">Re-place them</button></div>` : ""}
      <details open><summary>Page: ${esc(doc.paper.size)}${doc.paper.portrait ? ", portrait" : ""}</summary><dl class="kv edit">
        <dt>Paper</dt><dd><select data-page-size>${["A5", "A4", "A3", "A2", "A1", "A0", "A", "B", "C", "D", "E", "USLetter", "USLegal", "USLedger", "User"].map((n) => `<option${n === doc.paper.size ? " selected" : ""}>${n}</option>`).join("")}</select></dd>
        <dt>Size</dt><dd class="page-size"><input type="number" min="1" data-page-width value="${doc.paper.w}" title="Width mm"><span>×</span><input type="number" min="1" data-page-height value="${doc.paper.h}" title="Height mm"><span>mm</span></dd>
        <dt>Portrait</dt><dd><input type="checkbox" data-page-portrait${doc.paper.portrait ? " checked" : ""}></dd>
        ${[["title", "Title"], ["date", "Date"], ["rev", "Revision"], ["company", "Company"], ["comment1", "Comment"]].map(([k, label]) => `<dt>${label}</dt><dd><input class="mono" data-title-field="${k}" value="${esc(doc.title_block[k] || "")}"></dd>`).join("")}
      </dl></details>
      <h3>Parts</h3><table class="pins">${parts.map((s) => `<tr><td><a class="link" data-ref="${esc(s.ref)}">${esc(s.ref)}</a></td><td>${esc(s.value)}</td></tr>`).join("")}</table>`;
  }

  private netLink(doc: SchDocument, id: number | null): string {
    if (id === null) return '<span class="sub">—</span>';
    const net = doc.nets[id];
    return `<a class="link netname" data-net="${id}">${esc(net?.name || "net " + id)}</a>`;
  }

  private symbol(doc: SchDocument, sym: SymbolItem, pin?: number): string {
    const field = (name: string) => sym.fields.find((f) => f.name === name)?.text || "";
    const orient = `${sym.rot}°${sym.mirror ? `, mirror ${sym.mirror}` : ""}`;
    const flags = [sym.power && "power", sym.dnp && "DNP", !sym.in_bom && "not in BOM", !sym.on_board && "not on board", sym.missing && "symbol missing from cache"]
      .filter(Boolean)
      .join(", ");
    const datasheet = field("Datasheet");
    let out = `<h2>${esc(sym.ref)}</h2><div class="sub">${esc(sym.value)}</div>`;
    if (pin !== undefined && sym.pins[pin]) {
      const p = sym.pins[pin];
      out += `<h3>Pin</h3><dl class="kv"><dt>Pin</dt><dd>${esc(sym.ref)}.${esc(p.number)} ${esc(displayText(p.name))}</dd>
        <dt>Type</dt><dd>${esc(p.type)}</dd><dt>Net</dt><dd>${this.netLink(doc, p.net)}</dd></dl>`;
      if (p.net !== null) out += this.netPins(doc.nets[p.net]);
    }
    const input = (name: string, value: string, attrs: string) =>
      `<dt>${esc(name)}</dt><dd><input class="mono" ${attrs} value="${esc(value)}" spellcheck="false"></dd>`;
    const custom = sym.fields.filter((f) => !MANDATORY.includes(f.name) && !f.name.startsWith("Sim."));
    out += `<h3>Properties</h3><dl class="kv edit">
      ${sym.power ? `<dt>Reference</dt><dd class="mono">${esc(sym.ref)}</dd>` : input("Reference", sym.ref, 'data-edit="reference"')}
      ${input("Value", field("Value"), 'data-field="Value"')}
      ${sym.power ? "" : `<dt>Footprint</dt><dd class="field-row"><input class="mono" data-field="Footprint" placeholder="Library:Footprint" value="${esc(field("Footprint"))}" spellcheck="false">${this.actions.browseFootprint ? '<button class="x" data-browse-fp title="Choose from the footprint libraries">…</button>' : ""}</dd>`}
      ${input("Datasheet", datasheet === "~" ? "" : datasheet, 'data-field="Datasheet"')}
      ${custom.map((f) => `<dt>${esc(f.name)}</dt><dd class="field-row"><input class="mono" data-field="${esc(f.name)}" value="${esc(f.text)}" spellcheck="false"><button class="x" data-remove-field="${esc(f.name)}" title="Remove field">×</button></dd>`).join("")}
      <dt><input class="mono new-field-name" placeholder="new field"></dt><dd class="field-row"><input class="mono new-field-value" placeholder="value"><button class="x" data-add-field title="Add field">+</button></dd>
    </dl>
    ${sym.power ? "" : `<div class="flags">${FLAGS.map(([k, label]) => `<label><input type="checkbox" data-flag="${k}"${(sym as unknown as Record<string, boolean>)[k] ? " checked" : ""}> ${label}</label>`).join("")}</div>`}
    <h3>Symbol</h3><dl class="kv">
      <dt>Library</dt><dd class="mono">${esc(sym.lib_id)}</dd>
      <dt>Unit</dt><dd>${sym.unit}</dd>
      <dt>Orientation</dt><dd>${esc(orient)}</dd>
      ${datasheet && datasheet !== "~" && this.actions.datasheet ? `<dt>Datasheet</dt><dd><button class="btn" data-datasheet="${esc(datasheet)}" title="Open the datasheet in a tab">open</button></dd>` : ""}
      ${flags ? `<dt>Flags</dt><dd>${esc(flags)}</dd>` : ""}
    </dl>
    <div class="actions"><button class="btn" data-reset="${esc(sym.uuid)}" title="Put reference and value back where the library places them">Re-place texts</button>
      ${!sym.power && sym.on_board && this.actions.showInBoard ? `<button class="btn" data-show-board="${esc(sym.ref)}" title="Select ${esc(sym.ref)} on the board">Show in PCB</button>` : ""}</div>
    <div class="sub hint">R rotate, X / Y mirror, ⌘D duplicate, ⌘C copy, ⌫ delete</div>`;
    const visible = sym.pins.filter((p) => !p.hidden || sym.power);
    if (visible.length) {
      out += `<h3>Pins (${sym.pins.length})</h3><table class="pins">`;
      for (const p of sym.pins) {
        out += `<tr><td>${esc(p.number)}</td><td>${esc(displayText(p.name === "~" ? "" : p.name))}</td><td>${this.netLink(doc, p.net)}</td></tr>`;
      }
      out += "</table>";
    }
    return out;
  }

  private netPins(net: Net | undefined): string {
    if (!net) return "";
    const pins = net.pins.filter(([r]) => !r.startsWith("#"));
    if (!pins.length) return '<div class="sub">no component pins</div>';
    return `<div class="sub">${pins.length} pins: ${pins
      .map(([r, n]) => `<a class="link mono" data-ref="${esc(r)}">${esc(r)}.${esc(n)}</a>`)
      .join(" ")}</div>`;
  }

  private other(doc: SchDocument, hit: Hit): string {
    if (hit.kind === "sheet") {
      const s = doc.sheets.find((x) => x.uuid === hit.uuid);
      if (!s) return "";
      return `<h2>${esc(s.name)}</h2><div class="sub">hierarchical sheet</div><dl class="kv">
        <dt>File</dt><dd><a class="link mono" data-sheet="${esc(s.file)}">${esc(s.file)}</a></dd>
        <dt>Pins</dt><dd>${s.pins.length}</dd></dl>`;
    }
    if (hit.kind === "text") {
      const t = doc.texts.find((x) => x.uuid === hit.uuid);
      return `<h2>Text</h2><input class="mono" data-note-text="${esc(hit.uuid)}" value="${esc(t?.text)}" spellcheck="false">`;
    }
    if (hit.kind === "graphic") {
      const g = doc.graphics.find((x) => x.uuid === hit.uuid);
      return `<h2>Graphic</h2><div class="sub">${esc(g?.t)}</div>`;
    }
    if (hit.kind === "image") return `<h2>Image</h2><div class="sub">embedded PNG</div>`;
    const what = hit.kind === "label" ? doc.labels.find((l) => l.uuid === hit.uuid) : null;
    const net = hit.net !== null ? doc.nets[hit.net] : undefined;
    let out = `<h2 class="netname">${esc(net?.name || "(no net)")}</h2><div class="sub">${esc(
      what ? `${what.kind} label${what.shape ? ", " + what.shape : ""}` : hit.kind,
    )}</div>`;
    out += this.netPins(net);
    if (what) out += `<h3>Label</h3><input class="mono" data-note-text="${esc(what.uuid)}" value="${esc(what.text)}" spellcheck="false">`;
    return out;
  }
}
