// Board outline dialog (PCB workspace): one of four presets with its
// dimensions, or a DXF file - layer, preview of what would be written, then
// the confirmation. Nothing is written before the confirm button.

import { ApiError, outlineDxfImport, outlineDxfPreview, outlinePreset } from "../api/client";
import type { OutlinePlan, PcbDocument, Pt } from "../api/types";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

export type OutlineShape = "rect" | "rounded" | "circle" | "polygon";

export const SHAPE_FIELDS: Record<OutlineShape, [string, string][]> = {
  rect: [["width", "Width mm"], ["height", "Height mm"]],
  rounded: [["width", "Width mm"], ["height", "Height mm"], ["corner_radius", "Corner radius mm"]],
  circle: [["diameter", "Diameter mm"]],
  polygon: [],
};

/** Common board sizes for the Size select; `note` marks the one with a price remark. */
export const BOARD_SIZES: { id: string; label: string; width: number; height: number; note?: boolean }[] = [
  { id: "50x50", label: "50 × 50 mm", width: 50, height: 50 },
  { id: "80x80", label: "80 × 80 mm", width: 80, height: 80 },
  { id: "100x100", label: "100 × 100 mm · JLCPCB low price", width: 100, height: 100, note: true },
  { id: "100x160", label: "100 × 160 mm (Eurocard)", width: 100, height: 160 },
];

export const JLCPCB_NOTE = "JLCPCB low-price size: up to 102 × 102 mm, as of 2026-12-11.";
export const JLCPCB_LINK = "https://jlcpcb.com/help/article/in-what-cases-will-there-be-charged-extra";

/** "x, y" per line (or separated by ;) -> points, or the reason they are not. */
export function parsePoints(text: string): Pt[] | string {
  const rows = text.split(/[\n;]+/).map((r) => r.trim()).filter(Boolean);
  const out: Pt[] = [];
  for (const row of rows) {
    const nums = row.split(/[\s,]+/).filter(Boolean).map(Number);
    if (nums.length !== 2 || nums.some((n) => !isFinite(n))) return `"${row}" is not an x, y pair`;
    out.push([nums[0], nums[1]]);
  }
  return out.length >= 3 ? out : "a polygon needs 3 or more points";
}

/** The request body of a preset from the dialog's raw inputs, or the reason it is incomplete. */
export function presetBody(shape: OutlineShape, values: Record<string, string>): { body: Record<string, unknown> } | { error: string } {
  const body: Record<string, unknown> = { shape };
  for (const [name, label] of SHAPE_FIELDS[shape]) {
    const raw = (values[name] || "").trim();
    const num = Number(raw);
    if (!raw || !isFinite(num) || num <= 0) return { error: `${label.replace(/ mm$/, "")} must be a number above 0` };
    body[name] = num;
  }
  if (shape === "polygon") {
    const pts = parsePoints(values.points || "");
    if (typeof pts === "string") return { error: pts };
    body.points = pts;
  }
  return { body };
}

/** SVG path of an arc given as start, mid, end. */
export function arcPath(a: Pt, m: Pt, b: Pt): string {
  const d = 2 * (a[0] * (m[1] - b[1]) + m[0] * (b[1] - a[1]) + b[0] * (a[1] - m[1]));
  if (Math.abs(d) < 1e-12) return `M${a[0]} ${a[1]}L${b[0]} ${b[1]}`;
  const sq = (p: Pt) => p[0] * p[0] + p[1] * p[1];
  const cx = (sq(a) * (m[1] - b[1]) + sq(m) * (b[1] - a[1]) + sq(b) * (a[1] - m[1])) / d;
  const cy = (sq(a) * (b[0] - m[0]) + sq(m) * (a[0] - b[0]) + sq(b) * (m[0] - a[0])) / d;
  const r = Math.hypot(a[0] - cx, a[1] - cy);
  const cross = (m[0] - a[0]) * (b[1] - a[1]) - (m[1] - a[1]) * (b[0] - a[0]);
  const sweep = cross > 0 ? 1 : 0; // screen y points down: a right turn runs clockwise
  const ang = (p: Pt) => Math.atan2(p[1] - cy, p[0] - cx);
  let swept = (sweep ? ang(b) - ang(a) : ang(a) - ang(b)) % (2 * Math.PI);
  if (swept < 0) swept += 2 * Math.PI;
  const f = (n: number) => +n.toFixed(4);
  const rr = +r.toFixed(3);
  return `M${f(a[0])} ${f(a[1])}A${rr} ${rr} 0 ${swept > Math.PI ? 1 : 0} ${sweep} ${f(b[0])} ${f(b[1])}`;
}

/** The plan as an SVG drawing; hole candidates are drawn dashed. */
export function previewSvg(plan: OutlinePlan): string {
  const pad = Math.max(plan.width_mm, plan.height_mm) * 0.04 + 0.5;
  const sw = Math.max(plan.width_mm, plan.height_mm) / 220;
  const parts = plan.graphics.map((g) => {
    const p = g.points;
    if (g.kind === "circle") return `<circle cx="${p[0][0]}" cy="${p[0][1]}" r="${+(p[1][0] - p[0][0]).toFixed(4)}"/>`;
    if (g.kind === "arc") return `<path d="${arcPath(p[0], p[1], p[2])}"/>`;
    return `<path d="M${p[0][0]} ${p[0][1]}L${p[1][0]} ${p[1][1]}"/>`;
  });
  const holes = plan.holes.map((h) => `<circle class="hole" cx="${h.at[0]}" cy="${h.at[1]}" r="${h.diameter / 2}" stroke-dasharray="${sw * 3} ${sw * 2}"/>`);
  return `<svg class="ol-svg" viewBox="${-pad} ${-pad} ${plan.width_mm + 2 * pad} ${plan.height_mm + 2 * pad}" role="img" aria-label="Outline preview" fill="none" stroke="currentColor" stroke-width="${+sw.toFixed(4)}">${parts.join("")}${holes.join("")}</svg>`;
}

export const planSummary = (plan: OutlinePlan): string => {
  const n = plan.holes.length;
  const skipped = Object.entries(plan.skipped).map(([t, c]) => `${c} ${t}`).join(", ");
  return `${+plan.width_mm.toFixed(3)} × ${+plan.height_mm.toFixed(3)} mm, ${plan.loops} loop${plan.loops === 1 ? "" : "s"}, ${n} mounting-hole candidate${n === 1 ? "" : "s"}` +
    (plan.unit !== "mm" ? `, file unit ${plan.unit}` : "") + (skipped ? `, not imported: ${skipped}` : "");
};

export interface OutlineHost {
  file(): string;
  adopt(doc: PcbDocument, label: string): void;
}

const why = (err: unknown) => (err instanceof ApiError || err instanceof Error ? err.message : String(err));

export class OutlineDialog {
  private el: HTMLElement;
  private tab: "preset" | "dxf" = "preset";
  private dxf = "";
  private layers: string[] = [];
  private plan: OutlinePlan | null = null;
  private busy = false;

  constructor(parent: HTMLElement, private host: OutlineHost) {
    this.el = document.createElement("div");
    this.el.className = "dlg-back";
    this.el.id = "outline";
    this.el.hidden = true;
    this.el.innerHTML = `<div class="dlg outline" role="dialog" aria-modal="true" aria-label="Board outline" tabindex="-1">
      <div class="dlg-head"><b>Board outline</b><span class="sub">Edge.Cuts, drawn once, one undo step</span><button class="close" data-close title="Close (Esc)" aria-label="Close">×</button></div>
      <div class="ol-tabs seg" role="tablist"><button role="tab" data-tab="preset" class="sel">Preset shape</button><button role="tab" data-tab="dxf">From a DXF file</button></div>
      <div class="ol-body"></div>
      <div class="ol-msg" role="status" aria-live="polite"></div>
      <div class="dlg-foot"><span class="spacer"></span><button class="btn" data-close>Cancel</button><button class="btn primary" data-apply>Draw outline</button></div>
    </div>`;
    parent.appendChild(this.el);
    this.el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      if (t === this.el || t.closest("[data-close]")) return this.close();
      const tab = t.closest<HTMLElement>("[data-tab]");
      if (tab) {
        this.tab = tab.dataset.tab as "preset" | "dxf";
        return this.render();
      }
      if (t.closest("[data-apply]")) void this.apply();
    });
    this.el.addEventListener("change", (e) => {
      const t = e.target as HTMLInputElement | HTMLSelectElement;
      if (t.matches("[data-shape-pick]")) this.renderFields();
      else if (t.matches("[data-size-pick]")) this.pickSize(t.value);
      else if (t.matches("[data-dxf-file]")) void this.picked((t as HTMLInputElement).files?.[0] || null);
      else if (t.matches("[data-dxf-layer]")) void this.preview(t.value);
    });
    this.el.addEventListener("input", (e) => {
      // typing makes the size custom; the select's own writes fire no input event
      if ((e.target as HTMLElement).matches("[data-field=width], [data-field=height]")) this.setSize("custom");
    });
    this.el.addEventListener("keydown", (e) => {
      if (e.key === "Escape") this.close();
      e.stopPropagation(); // editor shortcuts stay out while the dialog is open
    });
  }

  get isOpen(): boolean {
    return !this.el.hidden;
  }

  open(): void {
    this.tab = "preset";
    this.dxf = "";
    this.layers = [];
    this.plan = null;
    this.render();
    this.el.hidden = false;
    (this.el.querySelector(".dlg") as HTMLElement).focus();
  }

  close(): void {
    this.el.hidden = true;
  }

  private msg(text: string, bad = false): void {
    const el = this.el.querySelector(".ol-msg") as HTMLElement;
    el.textContent = text;
    el.classList.toggle("bad", bad);
  }

  private render(): void {
    this.el.querySelectorAll<HTMLElement>("[data-tab]").forEach((b) => {
      b.classList.toggle("sel", b.dataset.tab === this.tab);
      b.setAttribute("aria-selected", String(b.dataset.tab === this.tab));
    });
    const body = this.el.querySelector(".ol-body") as HTMLElement;
    this.msg("");
    if (this.tab === "preset") {
      const sizes = BOARD_SIZES.map((z) => `<option value="${z.id}">${esc(z.label)}</option>`).join("");
      body.innerHTML = `<div class="ol-size"><label class="ol-row">Size<select data-size-pick>${sizes}<option value="custom" selected>Custom</option></select></label><div class="ol-size-note" id="ol-size-note" hidden>${esc(JLCPCB_NOTE)}<a href="${JLCPCB_LINK}" target="_blank" rel="noopener">JLCPCB help: when extra charges apply<svg viewBox="0 0 24 24" width="11" height="11" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M15 3h6v6"/><path d="M10 14 21 3"/><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/></svg></a></div></div>
        <label class="ol-row">Shape<select data-shape-pick><option value="rect">Rectangle</option><option value="rounded">Rounded rectangle</option><option value="circle">Circle</option><option value="polygon">Polygon</option></select></label><div class="ol-fields"></div>`;
      this.renderFields();
    } else {
      body.innerHTML = `<label class="ol-row">DXF file<input type="file" data-dxf-file accept=".dxf"></label>
        <label class="ol-row">Layer<select data-dxf-layer disabled></select></label>
        <div class="ol-preview"><div class="sub">Pick a DXF file to see its layers.</div></div>
        <label class="ol-check"><input type="checkbox" data-dxf-holes> Turn mounting-hole circles into non-plated holes (NPTH)</label>`;
    }
    this.gate();
  }

  /** Select the size entry; the note shows only for an entry that has one. */
  private setSize(id: string): void {
    const sel = this.el.querySelector("[data-size-pick]") as HTMLSelectElement;
    const shown = !!BOARD_SIZES.find((z) => z.id === id)?.note;
    sel.value = id;
    (this.el.querySelector(".ol-size-note") as HTMLElement).hidden = !shown;
    if (shown) sel.setAttribute("aria-describedby", "ol-size-note");
    else sel.removeAttribute("aria-describedby");
  }

  private pickSize(id: string): void {
    this.setSize(id);
    const size = BOARD_SIZES.find((z) => z.id === id);
    if (!size) return; // Custom: the fields stay as they are
    const shape = this.el.querySelector("[data-shape-pick]") as HTMLSelectElement;
    if (shape.value === "circle" || shape.value === "polygon") {
      shape.value = "rect";
      this.renderFields();
    }
    (this.el.querySelector("[data-field=width]") as HTMLInputElement).value = String(size.width);
    (this.el.querySelector("[data-field=height]") as HTMLInputElement).value = String(size.height);
  }

  private renderFields(): void {
    const shape = (this.el.querySelector("[data-shape-pick]") as HTMLSelectElement).value as OutlineShape;
    const defaults: Record<string, string> = { width: "50", height: "30", corner_radius: "3", diameter: "40" };
    (this.el.querySelector(".ol-fields") as HTMLElement).innerHTML =
      SHAPE_FIELDS[shape].map(([name, label]) => `<label class="ol-row">${esc(label)}<input class="mono" data-field="${name}" inputmode="decimal" value="${defaults[name] || ""}" spellcheck="false"></label>`).join("") +
      (shape === "polygon" ? `<label class="ol-row top">Points mm<textarea class="mono" data-field="points" rows="5" spellcheck="false" placeholder="one x, y per line">100, 100\n150, 100\n150, 130\n100, 130</textarea></label>` : "");
    this.msg("");
  }

  private gate(): void {
    const btn = this.el.querySelector("[data-apply]") as HTMLButtonElement;
    btn.textContent = this.tab === "preset" ? "Draw outline" : "Import outline";
    btn.disabled = this.busy || (this.tab === "dxf" && !this.plan);
  }

  private async picked(file: File | null): Promise<void> {
    this.plan = null;
    this.layers = [];
    this.dxf = "";
    const sel = this.el.querySelector("[data-dxf-layer]") as HTMLSelectElement;
    sel.replaceChildren();
    sel.disabled = true;
    this.gate();
    if (!file) return;
    try {
      this.dxf = await file.text();
      this.layers = (await outlineDxfPreview(this.dxf)).layers;
    } catch (err) {
      this.dxf = "";
      return this.failed(why(err));
    }
    sel.replaceChildren(new Option("choose a layer…", ""), ...this.layers.map((l) => new Option(l, l)));
    sel.disabled = false;
    (this.el.querySelector(".ol-preview") as HTMLElement).innerHTML = `<div class="sub">${this.layers.length} layer${this.layers.length === 1 ? "" : "s"} — choose the one that holds the outline.</div>`;
    this.msg("");
  }

  private failed(text: string): void {
    this.plan = null;
    (this.el.querySelector(".ol-preview") as HTMLElement).innerHTML = "";
    this.msg(text, true);
    this.gate();
  }

  private async preview(layer: string): Promise<void> {
    this.plan = null;
    this.gate();
    if (!layer || !this.dxf) return;
    try {
      this.plan = (await outlineDxfPreview(this.dxf, layer)).plan;
    } catch (err) {
      return this.failed(why(err));
    }
    if (!this.plan) return this.failed("the server returned no preview");
    (this.el.querySelector(".ol-preview") as HTMLElement).innerHTML = `${previewSvg(this.plan)}<div class="sub ol-sum">${esc(planSummary(this.plan))}</div>`;
    this.msg("");
    this.gate();
  }

  private async apply(): Promise<void> {
    if (this.busy) return;
    const file = this.host.file();
    let run: () => Promise<{ document: PcbDocument }>;
    let label: string;
    if (this.tab === "preset") {
      const shape = (this.el.querySelector("[data-shape-pick]") as HTMLSelectElement).value as OutlineShape;
      const values: Record<string, string> = {};
      this.el.querySelectorAll<HTMLInputElement>("[data-field]").forEach((i) => (values[i.dataset.field!] = i.value));
      const made = presetBody(shape, values);
      if ("error" in made) return this.msg(made.error, true);
      run = () => outlinePreset(file, made.body);
      label = `${shape} outline drawn`;
    } else {
      const plan = this.plan;
      if (!plan) return;
      const holes = (this.el.querySelector("[data-dxf-holes]") as HTMLInputElement).checked;
      run = () => outlineDxfImport(file, this.dxf, plan.layer, holes);
      label = `outline imported from DXF layer ${plan.layer}`;
    }
    this.busy = true;
    this.gate();
    try {
      const out = await run();
      this.host.adopt(out.document, label);
      this.close();
    } catch (err) {
      this.msg(why(err), true);
    } finally {
      this.busy = false;
      this.gate();
    }
  }
}
