// The Enclosure section of the assembly panel: markup and the job that builds the enclosure
// (a GLB for the 3D view, STEP/STL as downloads). The server builds it from the saved assembly.

import type { AsmEnclosure, EnclosureFormat, ExportJob } from "../api/types";
import { ENCLOSURE_LIMITS, ENCLOSURE_SCREWS, type EnclosureKey, type EnclosureNumberKey } from "./enclosureModel";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);

type EnclosureJob = Omit<ExportJob, "format"> & { format: EnclosureFormat };

export type EnclosureLine =
  | { kind: "running"; format: EnclosureFormat }
  | { kind: "built"; at: Date }
  | { kind: "ready"; format: EnclosureFormat; href: string; name: string }
  | { kind: "error"; message: string };

export interface EnclosureDeps {
  start(file: string, format: EnclosureFormat): Promise<EnclosureJob>;
  status(id: string): Promise<EnclosureJob>;
  wait(ms: number): Promise<void>;
  url(id: string): string;
  /** Put the GLB at `url` in the 3D scene (null: take the enclosure out). */
  show(url: string | null): Promise<void>;
  download(url: string, name: string): void;
  changed(): void;
}

const POLL_MS = 700;
const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));

export class EnclosureRunner {
  line: EnclosureLine | null = null;
  running: EnclosureFormat | null = null;
  inScene = false;
  private epoch = 0;

  constructor(private deps: EnclosureDeps) {}

  /** Start one job and follow it; a second start while one runs is ignored. */
  async run(file: string, format: EnclosureFormat): Promise<void> {
    if (this.running) return;
    const epoch = this.epoch;
    this.running = format;
    this.line = { kind: "running", format };
    this.deps.changed();
    try {
      let job = await this.deps.start(file, format);
      while (job.state === "running") {
        await this.deps.wait(POLL_MS);
        if (epoch !== this.epoch) return;
        job = await this.deps.status(job.id);
      }
      if (epoch !== this.epoch) return;
      if (job.state === "failed") throw new Error(job.message || `${format.toUpperCase()} export failed`);
      const url = this.deps.url(job.id);
      if (format === "glb") {
        await this.deps.show(url);
        if (epoch !== this.epoch) return this.deps.show(null);
        this.inScene = true;
        this.line = { kind: "built", at: new Date() };
      } else {
        const name = file.replace(/\.assembly\.json$/, "") + "." + format;
        this.line = { kind: "ready", format, href: url, name };
        this.deps.download(url, name);
      }
    } catch (err) {
      if (epoch !== this.epoch) return;
      this.line = { kind: "error", message: errText(err) };
    } finally {
      if (epoch === this.epoch) {
        this.running = null;
        this.deps.changed();
      }
    }
  }

  /** Another assembly: the enclosure leaves the scene, a job still running is forgotten. */
  reset(): void {
    this.epoch++;
    this.running = null;
    this.line = null;
    this.inScene = false;
    void this.deps.show(null).catch(() => {});
    this.deps.changed();
  }
}

// ---- markup -------------------------------------------------------------------- //

const svg = (body: string, cls = "") => `<svg class="ico${cls ? " " + cls : ""}" viewBox="0 0 24 24" aria-hidden="true">${body}</svg>`;
const I = {
  box: svg('<path d="M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z"></path><path d="m3.3 7 8.7 5 8.7-5"></path><path d="M12 22V12"></path>'),
  download: svg('<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"></path><path d="m7 10 5 5 5-5"></path><path d="M12 15V3"></path>'),
  spin: svg('<path d="M21 12a9 9 0 1 1-6.219-8.56"></path>', "asm-enc-spin"),
  check: svg('<path d="M20 6 9 17l-5-5"></path>'),
  alert: svg('<circle cx="12" cy="12" r="10"></circle><path d="M12 8v4M12 16h.01"></path>'),
};

const LABEL: Record<EnclosureKey, string> = {
  wall: "Wall", clearance: "Clearance", floor: "Floor", lid: "Lid", screw: "Screw",
  standoff: "Standoff", opening_margin: "Opening margin", connector_height: "Connector height",
};
const ORDER: EnclosureKey[] = ["wall", "clearance", "floor", "lid", "screw", "standoff", "opening_margin", "connector_height"];

/** The text under a field whose value was refused. */
export function fieldMessage(key: EnclosureKey, raw: string): string {
  if (key === "screw") return `Screw must be one of ${ENCLOSURE_SCREWS.join(", ")}. Not saved.`;
  const [lo, hi] = ENCLOSURE_LIMITS[key as EnclosureNumberKey];
  const n = raw.trim() === "" ? NaN : Number(raw);
  return Number.isFinite(n) ? `${LABEL[key]} must be ${lo} to ${hi} mm. Not saved.` : `${LABEL[key]} must be a number. Not saved.`;
}

export interface EnclosureView {
  fields: AsmEnclosure;
  saved: boolean;                                   // the assembly has an `enclosure` key
  errors: Partial<Record<EnclosureKey, string>>;
  line: EnclosureLine | null;
  running: EnclosureFormat | null;
  inScene: boolean;
}

const hhmm = (d: Date) => `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;

function lineHtml(l: EnclosureLine): string {
  switch (l.kind) {
    case "running":
      return `<div class="asm-enc-line">${I.spin}<span>${l.format === "glb" ? "Building the enclosure (GLB)…" : `Preparing ${l.format.toUpperCase()}…`}</span></div><div class="asm-enc-track" aria-hidden="true"><span></span></div>`;
    case "built":
      return `<div class="asm-enc-line ok">${I.check}<span>Enclosure shown in 3D, built ${hhmm(l.at)}</span></div>`;
    case "ready":
      return `<div class="asm-enc-line ok">${I.check}<span>${l.format.toUpperCase()} ready: <a class="mono" href="${esc(l.href)}" download="${esc(l.name)}">${esc(l.name)}</a></span></div>`;
    case "error":
      return `<div class="asm-enc-error" role="alert"><div class="asm-enc-etitle">${I.alert}<span>Enclosure not built</span></div><div class="mono">${esc(l.message)}</div></div>`;
  }
}

export function enclosureHtml(v: EnclosureView): string {
  const bad = Object.keys(v.errors).length;
  const status = bad ? `<span class="bad">${bad === 1 ? "1 value not saved" : `${bad} values not saved`}</span>` : `<span class="sub">${v.saved ? "saved" : "defaults"}</span>`;
  const field = (k: EnclosureKey) => {
    const err = v.errors[k];
    const a = err ? ` aria-invalid="true" aria-describedby="asm-enc-err-${k}"` : "";
    const ctl = k === "screw"
      ? `<select data-enc="screw" class="mono"${a}>${ENCLOSURE_SCREWS.map((s) => `<option value="${s}"${s === v.fields.screw ? " selected" : ""}>${s}</option>`).join("")}</select>`
      : (() => {
        const [lo, hi] = ENCLOSURE_LIMITS[k as EnclosureNumberKey];
        return `<input type="number" step="0.5" min="${lo}" max="${hi}" data-enc="${k}" value="${v.fields[k as EnclosureNumberKey]}" class="mono"${a}>`;
      })();
    const unit = k === "screw" ? "" : " (mm)";
    return `<label class="${err ? "invalid" : ""}">${LABEL[k]}${unit}${ctl}${err ? `<span class="asm-enc-ferr" id="asm-enc-err-${k}">${esc(err)}</span>` : ""}</label>`;
  };
  const busy = v.running !== null;
  const dl = (f: "step" | "stl") =>
    `<button type="button" class="btn${v.running === f ? " busy" : ""}" data-act="enc-${f}"${busy ? ' aria-disabled="true"' : ""}>${v.running === f ? I.spin : I.download}${v.running === f ? "Preparing…" : `Download ${f.toUpperCase()}`}</button>`;
  const build = `<button type="button" class="btn primary${v.running === "glb" ? " busy" : ""}" data-act="enc-build"${busy ? ' aria-disabled="true"' : ""}${v.running === "glb" ? ' title="Building…"' : ""}>${v.running === "glb" ? I.spin + "Building…" : I.box + (v.inScene ? "Rebuild enclosure" : "Build enclosure")}</button>`;
  return `<div class="asm-h"><h3>Enclosure</h3>${status}</div>
    ${v.saved ? "" : '<p class="sub asm-enc-hint">Not in the assembly yet: these are the defaults. Changing a value saves it with the assembly.</p>'}
    <div class="asm-grid">${ORDER.map(field).join("")}</div>
    <div class="asm-enc-actions">${build}<div class="asm-enc-dl">${dl("step")}${dl("stl")}</div></div>
    <div class="asm-enc-job" aria-live="polite">${v.line ? lineHtml(v.line) : ""}</div>`;
}
