// Fabrication output pane: pick the fab house, Generate, watch the three steps,
// then the generated files, one ZIP and the readiness audit. The job runs on
// the server; the pane polls it until it is done or failed.

import { ApiError, fabLayers, fabStart, fabStatus } from "../api/client";
import type { FabDrc, FabJob, FabLayer, FabProblem, FabZones } from "../api/types";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

export const STEP_LABELS: Record<string, string> = {
  drc: "Design rule check",
  zones: "Empty zone check",
  kicad_fab: "Gerbers, drill, positions and BOM",
  translate_bom_pnp: "JLCPCB format (BOM and CPL)",
  jlcpcb_audit: "Readiness audit",
  pcbway: "PCBWay format (BOM and positions)",
  nextpcb: "NextPCB format (BOM and CPL)",
};
export const HOUSE_OPTIONS = '<option value="jlcpcb" selected>JLCPCB</option><option value="pcbway">PCBWay</option><option value="nextpcb">NextPCB</option>';
const STEP_STATE: Record<string, string> = { pending: "waiting", running: "running…", done: "done", failed: "failed" };
const KIND_LABELS: [string, string][] = [["gerber", "Gerber"], ["drill", "Drill"], ["bom", "BOM"], ["cpl", "CPL (positions)"], ["other", "Other"]];
const POLL_MS = 600;

const svg = (paths: string) =>
  `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths}</svg>`;
const I_LAYERS = svg('<path d="m12.8 2.2 8.6 3.9a1 1 0 0 1 0 1.8l-8.6 3.9a2 2 0 0 1-1.6 0L2.6 7.9a1 1 0 0 1 0-1.8l8.6-3.9a2 2 0 0 1 1.6 0z"/><path d="m22 17.7-9.2 4.1a2 2 0 0 1-1.6 0L2 17.7"/><path d="m22 12.7-9.2 4.1a2 2 0 0 1-1.6 0L2 12.7"/>');
const I_ALERT = svg('<circle cx="12" cy="12" r="10"/><path d="M12 8v4M12 16h.01"/>');

const size = (n: number) => (n < 1024 ? `${n} B` : `${(n / 1024).toFixed(1)} kB`);

export function problemText(p: FabProblem): { col: "lcsc" | "rotation" | "dnp"; text: string } {
  if (p.kind === "missing_lcsc") return { col: "lcsc", text: "missing" };
  if (p.kind === "rotation_offset") return { col: "rotation", text: `${p.from}° → ${p.to}°` };
  if (p.kind === "rotation_manual") return { col: "rotation", text: "check manually" };
  return { col: "dnp", text: "DNP — left out" };
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** What stops a board from being ready, in plain words; "" when nothing does. */
function notReadyReason(drc: FabDrc, zones?: FabZones | null): string {
  const empty = zones?.ran ? zones.empty.length : 0;
  const parts = [drc.unrouted ? plural(drc.unrouted, "connection is", "connections are") + " not routed" : "",
    drc.errors ? plural(drc.errors, "design rule error", "design rule errors") : "",
    empty ? plural(empty, "empty zone", "empty zones") : ""].filter(Boolean);
  return parts.length > 1 ? `${parts.slice(0, -1).join(", ")} and ${parts[parts.length - 1]}` : parts.join("");
}

const ZONE_ICONS = {
  alert: '<circle cx="12" cy="12" r="10"/><line x1="12" x2="12" y1="8" y2="12"/><line x1="12" x2="12.01" y1="16" y2="16"/>',
  zone: '<path d="M5 3a2 2 0 0 0-2 2"/><path d="M19 3a2 2 0 0 1 2 2"/><path d="M21 19a2 2 0 0 1-2 2"/><path d="M5 21a2 2 0 0 1-2-2"/><path d="M9 3h1"/><path d="M9 21h1"/><path d="M14 3h1"/><path d="M14 21h1"/><path d="M3 9v1"/><path d="M21 9v1"/><path d="M3 14v1"/><path d="M21 14v1"/>',
  locate: '<line x1="2" x2="5" y1="12" y2="12"/><line x1="19" x2="22" y1="12" y2="12"/><line x1="12" x2="12" y1="2" y2="5"/><line x1="12" x2="12" y1="19" y2="22"/><circle cx="12" cy="12" r="7"/>',
};
const zoneIcon = (name: keyof typeof ZONE_ICONS) =>
  `<svg class="ico" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ZONE_ICONS[name]}</svg>`;

/** The empty-zone block, or the not-checked line; "" when the zones are fine or not reported. */
function renderZones(zones: FabZones | null | undefined): string {
  if (!zones) return "";
  if (!zones.ran) {
    return `<div class="fab-drc not-checked"><b>Zones not checked.</b> The empty-zone check did not run${zones.reason ? `: ${esc(zones.reason)}` : "."}</div>`;
  }
  if (!zones.empty.length) return "";
  const rows = zones.empty
    .map((z) => {
      const name = z.name ? esc(z.name) : '<i class="fab-zone-unnamed">Unnamed zone</i>';
      const label = `Show zone ${z.name || "Unnamed zone"}, net ${z.net}, layer ${z.layer} on the board`;
      return `<button type="button" class="fab-zone" data-zone="${esc(z.uuid)}" aria-label="${esc(label)}">${zoneIcon("zone")}<span class="fab-zone-name">${name}</span><span class="fab-zone-net mono">${esc(z.net)}</span><span class="fab-zone-layer mono">${esc(z.layer)}</span><span class="fab-zone-go">Show on board</span>${zoneIcon("locate")}</button>`;
    })
    .join("");
  return `<div class="fab-zones"><div class="fab-zones-head">${zoneIcon("alert")}<b>${plural(zones.empty.length, "empty zone", "empty zones")}</b><span class="sub">No copper fill after the zones were refilled. Click a zone to show it on the board.</span></div>${rows}</div>`;
}

/** The DRC result: counts, then a pass line, a warning count or the reason it was not checked. */
function renderDrc(drc: FabDrc | undefined, zones?: FabZones | null): string {
  if (!drc) return renderZones(zones);
  if (!drc.ran) {
    return `<div class="fab-drc not-checked"><b>Board not checked.</b> The design rule check did not run${drc.reason ? `: ${esc(drc.reason)}` : "."}</div>${renderZones(zones)}`;
  }
  const counts = `<span class="fab-drc-counts">${plural(drc.unrouted, "unrouted connection", "unrouted connections")}, ${plural(drc.errors, "DRC error", "DRC errors")}, ${plural(drc.warnings, "DRC warning", "DRC warnings")}</span>`;
  const zonesOk = !zones || (zones.ran && !zones.empty.length);
  const pass = !drc.unrouted && !drc.errors && zonesOk ? '<div class="fab-drc-pass">DRC check passed</div>' : "";
  return `<div class="fab-drc">${counts}</div>${renderZones(zones)}${pass}`;
}

/** The message above the file list for a board that is not ready; "" for a ready or unchecked one. */
function renderNotReady(drc: FabDrc | undefined, zones: FabZones | null | undefined, confirm: boolean): string {
  const why = drc?.ran ? notReadyReason(drc, zones) : "";
  if (!why) return "";
  const text = confirm
    ? `<b>This board is not ready for fabrication:</b> ${esc(why)}. Generate it anyway only if you know why.`
    : `<b>This board is not ready for fabrication:</b> ${esc(why)}. The package is marked not ready.`;
  return `<div class="fab-notready" role="alert">${text}${confirm ? ' <button class="btn" data-confirm>Generate anyway</button>' : ""}</div>`;
}

/** The job as the pane shows it. Every server string goes through esc(). */
export function renderJob(job: FabJob | null, error = "", layersError = "", layersBusy = false): string {
  if (error) return `<div class="fab-state failed" role="alert"><b>Could not start:</b> ${esc(error)}</div>`;
  if (!job) return '<div class="sub">Generate writes the Gerber and drill files and the BOM and positions for the chosen fab house. For JLCPCB it also checks every part for assembly.</div>';
  const steps = `<ol class="fab-steps">${job.steps
    .map((s) => `<li class="${esc(s.state)}"><span class="fab-step">${esc(STEP_LABELS[s.name] || s.name)}</span> <span class="fab-step-state">${esc(STEP_STATE[s.state] || s.state)}</span></li>`)
    .join("")}</ol>`;
  if (job.state === "running") {
    return `<div class="fab-state running"><b>Running</b> <progress aria-label="fabrication job running"></progress> <span class="sub">${job.elapsed_s.toFixed(1)} s</span></div>${steps}`;
  }
  if (job.state === "failed") {
    return `<div class="fab-state failed" role="alert"><b>Failed</b> in ${esc(STEP_LABELS[job.failed_step || ""] || job.failed_step)}: ${esc(job.message)}</div>${steps}${renderDrc(job.drc, job.zones)}`;
  }
  if (job.state === "needs_confirmation") {
    return `<div class="fab-state waiting"><b>Waiting for confirmation</b> <span class="sub">no files made yet</span></div>${steps}${renderDrc(job.drc, job.zones)}${renderNotReady(job.drc, job.zones, true)}`;
  }
  const files = job.files || [];
  const groups = KIND_LABELS.map(([kind, label]) => [label, files.filter((f) => f.kind === kind)] as const).filter(([, list]) => list.length);
  const fileList = groups
    .map(([label, list]) => `<div class="fab-group"><h3>${esc(label)}</h3><ul>${list
      .map((f) => `<li><a class="link mono" href="${esc(f.url)}" download="${esc(f.name.split("/").pop())}">${esc(f.name.split("/").pop())}</a> <span class="sub">${size(f.size)}</span></li>`)
      .join("")}</ul></div>`)
    .join("");
  const t = job.totals || {};
  const audit = job.audit || [];
  const table = audit.length
    ? `<table class="fab-audit"><thead><tr><th>Part</th><th>Value / footprint</th><th>LCSC part number</th><th>Rotation offset</th><th>DNP</th></tr></thead><tbody>${audit
        .map((row) => {
          const cols = { lcsc: [] as string[], rotation: [] as string[], dnp: [] as string[] };
          row.problems.forEach((p) => {
            const c = problemText(p);
            cols[c.col].push(c.text);
          });
          return `<tr><td class="mono">${esc(row.designators.join(", "))}</td><td><span class="mono">${esc(row.value)}</span> <span class="sub">${esc(row.footprint.split(":").pop())}</span></td>
            <td>${esc(cols.lcsc.join(", "))}</td><td>${esc(cols.rotation.join(", "))}</td><td>${esc(cols.dnp.join(", "))}</td></tr>`;
        })
        .join("")}</tbody></table>`
    : '<div class="fab-clean">No part has a problem: every part has an LCSC part number and no rotation needs a look.</div>';
  const totals = [
    `${t.bom_rows ?? 0} BOM rows`, `${t.cpl_rows ?? 0} placed parts`,
    t.filtered_orphans ? `${t.filtered_orphans} placement(s) without a BOM row dropped${t.filtered_orphan_samples?.length ? ` (${t.filtered_orphan_samples.join(", ")})` : ""}` : "",
    `${t.basic_count ?? 0} basic, ${t.extended_count ?? 0} extended parts`,
    t.extended_fee_usd ? `extended-part fee about ${t.extended_fee_usd} USD` : "",
    t.enrich_errors?.length ? `${t.enrich_errors.length} part lookup(s) failed` : "",
  ].filter(Boolean);
  const layersErr = layersError
    ? `<span class="fab-layers-err" role="alert">${I_ALERT}Could not load layers: ${esc(layersError)}</span>`
    : "";
  const layersBtn = layersBusy
    ? `<button class="btn fab-layers busy" data-layers aria-disabled="true">${I_LAYERS}Loading layers…</button>`
    : `<button class="btn fab-layers" data-layers>${I_LAYERS}Show over board</button>`;
  return `<div class="fab-state done"><b>Done</b> <span class="sub">${job.elapsed_s.toFixed(1)} s, ${files.length} files</span>
      ${layersErr}${layersBtn}<a class="btn primary fab-zip" href="${esc(job.zip)}" download="${esc(job.zip_name)}">Download ZIP</a></div>
    ${steps}${renderDrc(job.drc, job.zones)}${renderNotReady(job.drc, job.zones, false)}<div class="fab-files">${fileList}</div>
    <h3>Assembly readiness</h3><div class="sub">${esc(totals.join(", "))}</div>${table}`;
}

/** A click on an empty-zone row: asks the host to reveal that zone. True when it was one. */
export function revealZoneClick(
  target: { closest(sel: string): { dataset: { zone?: string } } | null },
  reveal: (uuid: string) => void,
): boolean {
  const uuid = target.closest("[data-zone]")?.dataset.zone;
  if (!uuid) return false;
  reveal(uuid);
  return true;
}

export interface FabHost {
  board(): string;
  /** Show the zone with this uuid on the board (switches to the PCB workspace). */
  revealZone(uuid: string): void;
  toast(text: string, bad?: boolean): void;
  /** Switches to the PCB view and draws a fab job's Gerber layers over the board. */
  showLayersOverBoard(jobId: string, layers: FabLayer[]): void;
}

export interface FabDeps {
  start(file: string, house: string, confirm?: boolean): Promise<FabJob>;
  status(id: string): Promise<FabJob>;
  wait(ms: number): Promise<void>;
}

const errText = (err: unknown) => (err instanceof ApiError || err instanceof Error ? err.message : String(err));

/** Starts a job and follows it; `changed` is called on every new state. */
export class FabTracker {
  job: FabJob | null = null;
  error = "";
  private starting = false;

  constructor(private deps: FabDeps, private changed: () => void) {}

  get busy(): boolean {
    return this.starting || this.job?.state === "running";
  }

  async start(file: string, house: string, confirm = false): Promise<void> {
    if (this.busy) return;
    this.starting = true;
    this.error = "";
    this.changed();
    try {
      this.job = await (confirm ? this.deps.start(file, house, true) : this.deps.start(file, house));
    } catch (err) {
      this.job = null;
      this.error = errText(err);
      this.starting = false;
      return this.changed();
    }
    this.starting = false;
    this.changed();
    while (this.job.state === "running") {
      await this.deps.wait(POLL_MS);
      try {
        this.job = await this.deps.status(this.job.id);
      } catch (err) {
        this.job = { ...this.job, state: "failed", failed_step: this.job.current || "", message: errText(err) };
      }
      this.changed();
    }
  }
}

export class FabDialog {
  private el: HTMLElement;
  private tracker: FabTracker;
  private layersError = "";
  private loadingLayers = false;

  constructor(parent: HTMLElement, private host: FabHost) {
    this.el = document.createElement("div");
    this.el.className = "dlg-back";
    this.el.id = "fab";
    this.el.hidden = true;
    this.el.innerHTML = `<div class="dlg fab" role="dialog" aria-modal="true" aria-label="Fabrication output" tabindex="-1">
      <div class="dlg-head"><b>Fabrication output</b><span class="sub fab-board"></span><button class="close" data-close title="Close (Esc)" aria-label="Close">×</button></div>
      <div class="fab-top"><label for="fab-house">Fab house</label>
        <select id="fab-house" data-house>${HOUSE_OPTIONS}</select>
        <button class="btn primary" data-generate>Generate</button></div>
      <div class="fab-body" aria-live="polite"></div>
    </div>`;
    parent.appendChild(this.el);
    this.tracker = new FabTracker(
      { start: fabStart, status: fabStatus, wait: (ms) => new Promise((r) => setTimeout(r, ms)) },
      () => this.render(),
    );
    this.el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      if (t === this.el || t.closest("[data-close]")) return this.close();
      if (revealZoneClick(t, (uuid) => { this.close(); this.host.revealZone(uuid); })) return;
      if (t.closest("[data-generate]")) void this.generate();
      if (t.closest("[data-confirm]")) void this.generate(true);
      if (t.closest("[data-layers]")) void this.showLayers();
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
    (this.el.querySelector(".fab-board") as HTMLElement).textContent = this.host.board() || "no board in this project";
    this.layersError = "";
    this.render();
    this.el.hidden = false;
    (this.el.querySelector(".dlg") as HTMLElement).focus();
  }

  close(): void {
    this.el.hidden = true;
  }

  private async generate(confirm = false): Promise<void> {
    const board = this.host.board();
    if (!board) return this.host.toast("this project has no board to export", true);
    const house = (this.el.querySelector("[data-house]") as HTMLSelectElement).value;
    await this.tracker.start(board, house, confirm);
  }

  /** Loads the job's layers; only a successful answer closes the dialog. */
  private async showLayers(): Promise<void> {
    const job = this.tracker.job;
    if (!job || job.state !== "done" || this.loadingLayers) return;
    this.loadingLayers = true;
    this.layersError = "";
    this.render();
    try {
      const layers = await fabLayers(job.id);
      this.loadingLayers = false;
      this.render();
      this.host.showLayersOverBoard(job.id, layers);
      this.close();
    } catch (err) {
      this.loadingLayers = false;
      this.layersError = errText(err);
      this.render();
    }
  }

  private render(): void {
    (this.el.querySelector("[data-generate]") as HTMLButtonElement).disabled = this.tracker.busy;
    (this.el.querySelector(".fab-body") as HTMLElement).innerHTML = renderJob(this.tracker.job, this.tracker.error, this.layersError, this.loadingLayers);
  }
}
