// "Export board as DXF": the options dialog (layers, one file or one per layer, drill holes).
// The decisions (defaults, result line, confirm) are plain functions; the dialog is the DOM around them.
import type { DxfOptions, RenderFormat } from "../api/types";

/** KiCad's standard layer names, grouped as the dialog shows them. */
export const DXF_LAYER_GROUPS: { caption: string; layers: string[] }[] = [
  { caption: "Outline", layers: ["Edge.Cuts", "Margin"] },
  { caption: "Copper", layers: ["F.Cu", "B.Cu"] },
  { caption: "Silkscreen", layers: ["F.SilkS", "B.SilkS"] },
  { caption: "Mask", layers: ["F.Mask", "B.Mask"] },
  { caption: "Drawings", layers: ["Dwgs.User", "Cmts.User"] },
  { caption: "Fabrication", layers: ["F.Fab", "B.Fab"] },
];

export const dxfDefaults = (): DxfOptions => ({ layers: ["Edge.Cuts"], per_layer: false, drill_holes: false });

export const toggleLayer = (layers: string[], layer: string, on: boolean): string[] =>
  on ? (layers.includes(layer) ? layers : [...layers, layer]) : layers.filter((l) => l !== layer);

/** What will download; "" when no layer is chosen. `design` is the board's name without extension. */
export function dxfResultLine(design: string, o: Pick<DxfOptions, "layers" | "per_layer">): string {
  if (!o.layers.length) return "";
  if (o.per_layer && o.layers.length > 1) return `Downloads ${design}-dxf.zip (${o.layers.length} files, one per layer)`;
  return `Downloads ${design}.dxf`;
}

/** Confirm: starts the export; nothing is started (false) without a layer. */
export function submitDxf(
  file: string,
  o: DxfOptions,
  start: (file: string, format: RenderFormat, dxf: DxfOptions) => void,
): boolean {
  if (!o.layers.length) return false;
  start(file, "dxf", { layers: [...o.layers], per_layer: o.per_layer, drill_holes: o.drill_holes });
  return true;
}

const esc = (s: string) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);
const ALERT = `<svg class="ico" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M12 8v4M12 16h.01"/></svg>`;
const NOTE = "Copper is exported as filled contours, Edge.Cuts as centre lines.";
const NONE = "Choose at least one layer to export.";

const baseName = (file: string) => (file.split("/").pop() ?? file).replace(/\.kicad_pcb$/, "");

export class DxfExportDialog {
  private el: HTMLElement | null = null;
  private opener: HTMLElement | null = null;
  private o: DxfOptions = dxfDefaults();
  private file = "";
  private onKey = (e: KeyboardEvent): void => this.key(e);

  constructor(private start: (file: string, format: RenderFormat, dxf: DxfOptions) => void) {}

  get isOpen(): boolean { return !!this.el; }

  open(file: string): void {
    if (this.el) return;
    this.file = file;
    this.o = dxfDefaults();
    this.opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const groups = DXF_LAYER_GROUPS.map((g) => `<div class="dxf-group"><div class="dxf-cap">${g.caption}</div>${g.layers
      .map((l) => `<label class="dxf-layer mono"><input type="checkbox" name="layer" value="${esc(l)}"${this.o.layers.includes(l) ? " checked" : ""}>${esc(l)}</label>`).join("")}</div>`).join("");
    const el = document.createElement("div");
    el.className = "dlg-back dxf-dlg";
    el.innerHTML = `<div class="dlg" role="dialog" aria-modal="true" aria-labelledby="dxf-title">
      <div class="dlg-head"><b id="dxf-title">Export board as DXF</b><button type="button" class="close" data-close title="Close (Esc)" aria-label="Close">×</button></div>
      <div class="dlg-body">
        <div class="row"><span>Board</span><span class="mono dxf-file">${esc(file.split("/").pop() ?? file)}</span></div>
        <fieldset class="dxf-layers"><legend>Layers</legend><div class="dxf-grid">${groups}</div>
          <div class="dxf-note" data-note></div></fieldset>
        <div class="row"><span>Output</span><div class="seg">
          <button type="button" data-per="0" aria-pressed="true" class="sel">One file</button>
          <button type="button" data-per="1" aria-pressed="false">One file per layer</button></div></div>
        <div class="dxf-result mono" data-result></div>
        <label class="check"><input type="checkbox" name="drill"><span>Include drill holes</span></label>
        <div class="dxf-hint">When off, pad and via holes are left out, so they are not cut as circles.</div>
      </div>
      <div class="dlg-foot"><span class="spacer"></span>
        <button type="button" class="btn" data-close>Cancel</button>
        <button type="button" class="btn primary" data-go>Export</button></div>
    </div>`;
    document.body.appendChild(el);
    this.el = el;
    el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      const per = t.closest<HTMLElement>("[data-per]");
      if (e.target === el || t.closest("[data-close]")) this.close();
      else if (per) { this.o.per_layer = per.dataset.per === "1"; this.sync(); }
      else if (t.closest("[data-go]")) this.confirm();
    });
    el.addEventListener("change", (e) => {
      const t = e.target as HTMLInputElement;
      if (t.name === "layer") this.o.layers = toggleLayer(this.o.layers, t.value, t.checked);
      else if (t.name === "drill") this.o.drill_holes = t.checked;
      this.sync();
    });
    document.addEventListener("keydown", this.onKey, true);
    this.sync();
    el.querySelector<HTMLElement>("input[name=layer]")!.focus();
  }

  close(): void {
    this.el?.remove();
    this.el = null;
    document.removeEventListener("keydown", this.onKey, true);
    this.opener?.focus();
    this.opener = null;
  }

  private confirm(): void {
    if (!submitDxf(this.file, this.o, this.start)) return;
    this.close();
  }

  private sync(): void {
    const el = this.el!;
    const none = !this.o.layers.length;
    el.querySelectorAll<HTMLElement>("[data-per]").forEach((b) => {
      const on = (b.dataset.per === "1") === this.o.per_layer;
      b.classList.toggle("sel", on);
      b.setAttribute("aria-pressed", String(on));
    });
    const result = el.querySelector<HTMLElement>("[data-result]")!;
    result.textContent = dxfResultLine(baseName(this.file), this.o);
    result.hidden = none;
    const note = el.querySelector<HTMLElement>("[data-note]")!;
    note.className = none ? "dxf-note bad" : "dxf-note";
    note.innerHTML = none ? `${ALERT}<span>${NONE}</span>` : esc(NOTE);
    el.querySelector(".dxf-layers")!.classList.toggle("bad", none);
    const go = el.querySelector<HTMLElement>("[data-go]")!;
    go.classList.toggle("busy", none);
    if (none) { go.setAttribute("aria-disabled", "true"); go.title = "Choose at least one layer"; }
    else { go.removeAttribute("aria-disabled"); go.removeAttribute("title"); }
  }

  private key(e: KeyboardEvent): void {
    if (!this.el) return;
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); this.close(); return; }
    if (e.key !== "Tab") return;
    const order = [...this.el.querySelectorAll<HTMLElement>("input, .seg button, .dlg-foot button, .dlg-head button")];
    const at = order.indexOf(document.activeElement as HTMLElement);
    e.preventDefault();
    order[(at + (e.shiftKey ? -1 : 1) + order.length) % order.length].focus();
  }
}
