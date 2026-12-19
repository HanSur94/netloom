// Calculators dialog (command menu > Tools): the backend PCB calculators
// (trace width, impedance, via current) behind POST /api/v1/calc. Pure request
// and result helpers first, then the dialog. Typed values stay for the page session.

import { ApiError, calc } from "../api/client";
import type { CalcBody, CalcResponse } from "../api/types";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

export type CalcMode = "trace-width" | "impedance" | "via-current";
export type CalcShape = "microstrip" | "stripline";
export type CalcKey = CalcMode | CalcShape;

export interface CalcField { key: string; label: string; unit: string }

export const CALC_FIELDS: Record<Exclude<CalcKey, "impedance">, CalcField[]> = {
  "trace-width": [
    { key: "current_a", label: "Current", unit: "A" },
    { key: "rise_k", label: "Temperature rise", unit: "K" },
    { key: "copper_um", label: "Copper", unit: "µm" },
  ],
  microstrip: [
    { key: "width_mm", label: "Trace width", unit: "mm" },
    { key: "height_mm", label: "Dielectric height", unit: "mm" },
    { key: "er", label: "εr", unit: "" },
    { key: "t_um", label: "Copper", unit: "µm" },
  ],
  stripline: [
    { key: "width_mm", label: "Trace width", unit: "mm" },
    { key: "spacing_mm", label: "Plane spacing", unit: "mm" },
    { key: "er", label: "εr", unit: "" },
    { key: "t_um", label: "Copper", unit: "µm" },
  ],
  "via-current": [
    { key: "drill_mm", label: "Drill", unit: "mm" },
    { key: "plating_um", label: "Plating", unit: "µm" },
    { key: "rise_k", label: "Temperature rise", unit: "K" },
  ],
};

type FieldKey = keyof typeof CALC_FIELDS;
export type CalcInputs = Record<FieldKey, Record<string, string>>;

export const defaultInputs = (): CalcInputs => ({
  "trace-width": { current_a: "2", rise_k: "10", copper_um: "35" },
  microstrip: { width_mm: "0.3", height_mm: "0.2", er: "4.3", t_um: "35" },
  stripline: { width_mm: "0.2", spacing_mm: "0.5", er: "4.3", t_um: "35" },
  "via-current": { drill_mm: "0.3", plating_um: "25", rise_k: "10" },
});

export interface CalcState { mode: CalcMode; shape: CalcShape; internal: boolean; inputs: CalcInputs }

const fieldKey = (s: CalcState): FieldKey => (s.mode === "impedance" ? s.shape : s.mode);

/** A finite number from input text, else null (the backend then answers with its error). */
const num = (raw: string | undefined): number | null => {
  const t = (raw ?? "").trim();
  if (!t) return null;
  const n = Number(t);
  return Number.isFinite(n) ? n : null;
};

/** The POST /api/v1/calc body for the current mode; the client does no validation. */
export function calcBody(s: CalcState): CalcBody {
  const key = fieldKey(s);
  const vals: Record<string, number | null> = {};
  for (const f of CALC_FIELDS[key]) vals[f.key] = num(s.inputs[key][f.key]);
  if (s.mode === "trace-width") return { kind: "trace-width", ...vals, internal: s.internal } as CalcBody;
  if (s.mode === "impedance") return { kind: "impedance", type: s.shape, ...vals } as CalcBody;
  return { kind: "via-current", ...vals } as CalcBody;
}

/** Two decimals and the unit; ohm is written Ω. */
export const formatValue = (value: number, unit: string): string =>
  `${value.toFixed(2)} ${unit === "ohm" ? "Ω" : unit}`.trim();

export type CalcView =
  | { kind: "result"; value: string; ipc2221: string; method: string; note: string }
  | { kind: "error"; text: string };

/** What the result box shows: the route's error text, a network failure, or the result. */
export function calcView(out: CalcResponse | Error): CalcView {
  if (out instanceof Error) {
    return { kind: "error", text: out instanceof ApiError && out.status === 0 ? "Server not reachable" : out.message };
  }
  if (!out.ok) return { kind: "error", text: String(out.error ?? "calculation failed") };
  const ipc = typeof out.ipc2221_external_mm === "number" ? `IPC-2221: ${formatValue(out.ipc2221_external_mm, "mm")}` : "";
  return { kind: "result", value: formatValue(out.value, out.unit), ipc2221: ipc, method: out.method ?? "", note: out.note ?? "" };
}

const MODES: [string, string][] = [["trace-width", "Trace width"], ["impedance", "Impedance"], ["via-current", "Via current"]];

export class CalculatorsDialog {
  private el: HTMLElement;
  private state: CalcState = { mode: "trace-width", shape: "microstrip", internal: false, inputs: defaultInputs() };
  private busy = false;
  private seq = 0;

  constructor(parent: HTMLElement) {
    this.el = document.createElement("div");
    this.el.className = "dlg-back";
    this.el.id = "calculators";
    this.el.hidden = true;
    parent.appendChild(this.el);
    this.el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      if (t === this.el || t.closest("[data-close]")) return this.close();
      const mode = t.closest<HTMLElement>("[data-mode]");
      if (mode) { this.state.mode = mode.dataset.mode as CalcMode; return this.render(); }
      const shape = t.closest<HTMLElement>("[data-shape]");
      if (shape) { this.state.shape = shape.dataset.shape as CalcShape; return this.render(); }
      const layer = t.closest<HTMLElement>("[data-layer]");
      if (layer) { this.state.internal = layer.dataset.layer === "internal"; return this.render(); }
      if (t.closest("[data-run]")) void this.run();
    });
    this.el.addEventListener("keydown", (e) => {
      if (e.key === "Escape") this.close();
      else if (e.key === "Enter" && (e.target as HTMLElement).matches("input")) void this.run();
      e.stopPropagation(); // editor shortcuts stay out while the dialog is open
    });
    this.el.addEventListener("input", (e) => {
      const inp = e.target as HTMLInputElement;
      if (inp.dataset.key) this.state.inputs[fieldKey(this.state)][inp.dataset.key] = inp.value;
    });
  }

  get isOpen(): boolean {
    return !this.el.hidden;
  }

  open(): void {
    this.state.mode = "trace-width";
    this.el.hidden = false;
    this.render();
  }

  close(): void {
    this.seq++; // a late answer must not land in a closed dialog
    this.busy = false;
    this.el.hidden = true;
  }

  private seg(attr: string, items: [string, string][], sel: string, cls = ""): string {
    return `<div class="seg ${cls}">${items.map(([v, l]) =>
      `<button type="button" data-${attr}="${v}" class="${v === sel ? "sel" : ""}" aria-pressed="${v === sel}">${l}</button>`).join("")}</div>`;
  }

  private render(): void {
    const s = this.state;
    const key = fieldKey(s);
    const rows = CALC_FIELDS[key].map((f) =>
      `<label class="row"><span class="lbl">${esc(f.label)}</span><input class="mono" type="number" step="any" data-key="${f.key}" value="${esc(s.inputs[key][f.key])}" aria-label="${esc(f.label + (f.unit ? ` in ${f.unit}` : ""))}"><span class="sub">${esc(f.unit)}</span></label>`).join("");
    this.el.innerHTML = `<div class="dlg calc" role="dialog" aria-modal="true" aria-label="Calculators">
      <div class="dlg-head"><b>Calculators</b><span class="sub">PCB rules of thumb</span><button class="close" data-close title="Close (Esc)" aria-label="Close">×</button></div>
      <div class="dlg-body">
        ${this.seg("mode", MODES, s.mode)}
        ${s.mode === "impedance" ? this.seg("shape", [["microstrip", "Microstrip"], ["stripline", "Stripline"]], s.shape, "small") : ""}
        ${rows}
        ${s.mode === "trace-width" ? `<div class="row"><span class="lbl">Layer</span>${this.seg("layer", [["external", "External"], ["internal", "Internal"]], s.internal ? "internal" : "external", "small")}</div>` : ""}
        <div class="calc-res" aria-live="polite"><span class="idle">Press Calculate to run.</span></div>
      </div>
      <div class="dlg-foot"><span class="sub">Approximations for planning; check the fab's rules.</span><span class="spacer"></span><button class="btn" data-close>Close</button><button class="btn primary" data-run>Calculate</button></div>
    </div>`;
    this.seq++; // an answer for the previous mode must not land here
    this.busy = false;
    this.el.querySelector<HTMLInputElement>("input[data-key]")?.focus();
  }

  private show(v: CalcView | "busy"): void {
    const box = this.el.querySelector<HTMLElement>(".calc-res")!;
    const run = this.el.querySelector<HTMLElement>("[data-run]")!;
    run.classList.toggle("busy", v === "busy");
    if (v === "busy") run.setAttribute("aria-disabled", "true"); else run.removeAttribute("aria-disabled");
    box.classList.toggle("err", v !== "busy" && v.kind === "error");
    box.removeAttribute("role");
    if (v === "busy") { box.innerHTML = `<span class="busy-t">Calculating…</span>`; return; }
    if (v.kind === "error") { box.setAttribute("role", "alert"); box.innerHTML = `<span class="err-t">${esc(v.text)}</span>`; return; }
    box.innerHTML = `<div class="top"><span class="val mono">${esc(v.value)}</span>${v.ipc2221 ? `<span class="alt mono">${esc(v.ipc2221)}</span>` : ""}</div>`
      + `<div class="method">${esc(v.method)}</div><div class="note">${esc(v.note)}</div>`;
  }

  private async run(): Promise<void> {
    if (this.busy) return;
    this.busy = true;
    const seq = ++this.seq;
    this.show("busy");
    let out: CalcResponse | Error;
    try {
      out = await calc(calcBody(this.state));
    } catch (err) {
      out = err instanceof Error ? err : new Error(String(err));
    }
    if (seq !== this.seq) return; // closed or mode switched meanwhile
    this.busy = false;
    this.show(calcView(out));
  }
}
