// Thermal estimate (PCB workspace): P and θJA per footprint plus the ambient
// temperature, POSTed to /api/v1/sim/thermal; the per-part Tj results go to
// the checks panel as kind "Thermal". Entered values live in memory for this
// page session only.

import { ApiError, thermalEstimate } from "../api/client";
import type { CheckResult, ThermalRequest, ThermalResponse, Violation } from "../api/types";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

export const DEFAULT_AMBIENT = 25;

export interface ThermalPart { ref: string; value: string }
/** Raw input text per ref. */
export type ThermalInputs = Record<string, { p: string; theta: string }>;

/** What was entered this page session: per board file the inputs and the ambient text. */
const session = new Map<string, { inputs: ThermalInputs; ambient: string }>();

export function remembered(file: string): { inputs: ThermalInputs; ambient: string } {
  return session.get(file) ?? { inputs: {}, ambient: String(DEFAULT_AMBIENT) };
}

export function remember(file: string, inputs: ThermalInputs, ambient: string): void {
  session.set(file, { inputs: structuredClone(inputs), ambient });
}

/** A finite number from input text, else null (empty and non-numeric inputs are left out). */
const num = (raw: string | undefined): number | null => {
  const t = (raw ?? "").trim();
  if (!t) return null;
  const n = Number(t);
  return Number.isFinite(n) ? n : null;
};

export function thermalBody(file: string, ambient: string, inputs: ThermalInputs): ThermalRequest {
  const parts: ThermalRequest["parts"] = {};
  for (const [ref, v] of Object.entries(inputs)) {
    const power_w = num(v.p);
    const theta_ja = num(v.theta);
    if (power_w === null && theta_ja === null) continue;
    parts[ref] = {};
    if (power_w !== null) parts[ref].power_w = power_w;
    if (theta_ja !== null) parts[ref].theta_ja = theta_ja;
  }
  return { file, ambient_c: num(ambient) ?? DEFAULT_AMBIENT, parts };
}

const fmt = (n: number | null, d: number) => (n === null || n === undefined ? "—" : n.toFixed(d));

/** The response as a checks-panel result: findings -> violations, {x, y} -> [x, y]. */
export function thermalResult(res: ThermalResponse): CheckResult {
  const violations: Violation[] = res.findings.map((f) => {
    const pos: [number | null, number | null] = f.position ? [f.position.x, f.position.y] : [null, null];
    const label = f.items[0]?.description ?? f.ref;
    const src = (s: string | null | undefined) => (s ? ` ${s}` : "");
    const sources = `${label} · P ${fmt(f.power_w, 2)} W${src(f.power_source)} · θJA ${fmt(f.theta_ja, 1)} °C/W${src(f.theta_ja_source)} · Ta ${fmt(f.ta_c, 1)} °C${src(f.ta_source)}`;
    return {
      group: f.group, type: f.type, severity: f.severity, description: f.description,
      items: [{ description: sources, pos }, ...(f.note ? [{ description: f.note, pos: [null, null] as [null, null] }] : [])],
    };
  });
  const op = res.operating_point;
  return { violations, errors: res.errors, warnings: res.warnings, ...(op && !op.available && op.message ? { message: op.message } : {}) };
}

/** The part of the checks panel the run drives. */
export interface ThermalSink {
  running(kind: string, what?: string): void;
  show(res: CheckResult, kind: string): void;
  fail(message: string): void;
}

/** POST the entered values and hand the outcome to the panel; a failure goes to fail(). */
export async function runThermal(
  file: string, ambient: string, inputs: ThermalInputs, sink: ThermalSink,
  post: (body: ThermalRequest) => Promise<ThermalResponse> = thermalEstimate,
): Promise<void> {
  sink.running("Thermal", "estimating…");
  try {
    sink.show(thermalResult(await post(thermalBody(file, ambient, inputs))), "Thermal");
  } catch (err) {
    sink.fail(`Thermal estimate: ${err instanceof ApiError && err.status ? `${err.status} ` : ""}${err instanceof Error ? err.message : String(err)}`);
  }
}

const natural = (a: string, b: string) => a.localeCompare(b, undefined, { numeric: true });

export interface ThermalHost {
  file(): string;
  parts(): ThermalPart[];
  /** Run with the stored values (the workspace owns the panel and the busy state). */
  run(ambient: string, inputs: ThermalInputs): void;
}

export class ThermalDialog {
  private el: HTMLElement;

  constructor(parent: HTMLElement, private host: ThermalHost) {
    this.el = document.createElement("div");
    this.el.className = "dlg-back";
    this.el.id = "thermal";
    this.el.hidden = true;
    parent.appendChild(this.el);
    this.el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      if (t === this.el || t.closest("[data-close]")) return this.close();
      if (t.closest("[data-run]")) this.submit();
    });
    this.el.addEventListener("keydown", (e) => {
      if (e.key === "Escape") this.close();
      else if (e.key === "Enter" && (e.target as HTMLElement).matches("input")) this.submit();
      e.stopPropagation(); // editor shortcuts stay out while the dialog is open
    });
    // values are kept even when the dialog is closed without running
    this.el.addEventListener("input", () => this.store());
  }

  get isOpen(): boolean {
    return !this.el.hidden;
  }

  open(): void {
    const file = this.host.file();
    const mem = remembered(file);
    const rows = [...this.host.parts()].sort((a, b) => natural(a.ref, b.ref));
    this.el.innerHTML = `<div class="dlg thermal" role="dialog" aria-modal="true" aria-label="Thermal estimate">
      <div class="dlg-head"><b>Thermal estimate</b><span class="mono sub">${esc(file)}</span><button class="close" data-close title="Close (Esc)" aria-label="Close">×</button></div>
      <div class="dlg-body">
        <label class="th-amb"><span>Ambient</span><input class="mono" type="number" step="any" data-ambient value="${esc(mem.ambient)}" aria-label="Ambient temperature in °C"><span class="sub">°C</span></label>
        <div class="hint">Tj = Ta + P × θJA per part. Leave P empty for parts that dissipate nothing; leave θJA empty to use the package default.</div>
        <div class="th-table"><table>
          <thead><tr><th class="ref">Ref</th><th>Value</th><th class="num">P (W)</th><th class="num">θJA (°C/W)</th></tr></thead>
          <tbody>${rows.map((r) => {
            const v = mem.inputs[r.ref];
            return `<tr data-ref="${esc(r.ref)}"><td class="ref mono">${esc(r.ref)}</td><td class="val">${esc(r.value)}</td>
              <td class="num"><input class="mono" type="number" step="any" min="0" data-p placeholder="—" value="${esc(v?.p ?? "")}" aria-label="P of ${esc(r.ref)} in W"></td>
              <td class="num"><input class="mono" type="number" step="any" min="0" data-theta placeholder="package" value="${esc(v?.theta ?? "")}" aria-label="θJA of ${esc(r.ref)} in °C/W"></td></tr>`;
          }).join("")}</tbody></table></div>
      </div>
      <div class="dlg-foot"><span class="sub">Values are kept until you reload the page.</span><span class="spacer"></span><button class="btn" data-close>Cancel</button><button class="btn primary" data-run>Run estimate</button></div>
    </div>`;
    this.el.hidden = false;
    this.el.querySelector<HTMLInputElement>("[data-ambient]")?.focus();
  }

  close(): void {
    this.el.hidden = true;
  }

  private read(): { ambient: string; inputs: ThermalInputs } {
    const inputs: ThermalInputs = {};
    this.el.querySelectorAll<HTMLElement>("tr[data-ref]").forEach((tr) => {
      inputs[tr.dataset.ref!] = {
        p: tr.querySelector<HTMLInputElement>("[data-p]")!.value,
        theta: tr.querySelector<HTMLInputElement>("[data-theta]")!.value,
      };
    });
    return { ambient: this.el.querySelector<HTMLInputElement>("[data-ambient]")?.value ?? String(DEFAULT_AMBIENT), inputs };
  }

  private store(): { ambient: string; inputs: ThermalInputs } {
    const cur = this.read();
    remember(this.host.file(), cur.inputs, cur.ambient);
    return cur;
  }

  private submit(): void {
    const cur = this.store();
    this.close();
    this.host.run(cur.ambient, cur.inputs);
  }
}
