// Autorouter panel (PCB workspace): preset and layers, start, live progress
// over the push channel, stop with keep or discard, and the result as a ghost
// to apply or dismiss. The state handling is pure (panelControls, applyEvent).

import { ApiError, autorouteAction, autoroutePresets, autorouteStart, autorouteStatus, chatGhost } from "../api/client";
import type { RouteEvent, RouteJob, RoutePreset } from "../api/types";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

export const LINES_SHOWN = 200;

export interface RoutePanelState {
  file: string;
  job: RouteJob | null;
  /** a refused start or a failed request: shown until the next action */
  message: string;
  /** the ghost of this job was applied or dismissed here */
  resolved: "" | "applied" | "dismissed";
}

export const emptyState = (file: string): RoutePanelState => ({ file, job: null, message: "", resolved: "" });

export type RoutePhase = "idle" | "running" | "stopping" | "decide" | "finished" | "error";

/** Where the panel stands: a job's server state folded into what the user can do next. */
export function phaseOf(s: RoutePanelState): RoutePhase {
  const j = s.job;
  if (!j) return "idle";
  if (j.state === "running") return "running";
  if (j.state === "stopping") return "stopping";
  if (j.state === "stopped") return j.partial ? "decide" : "idle";
  if (j.state === "error") return "error";
  if (j.state === "finished" || j.state === "kept") return "finished";
  return "idle"; // discarded
}

export interface RouteControls {
  start: boolean;
  stop: boolean;
  /** keep / discard: only for a run the user stopped that left a partial result */
  decide: boolean;
  /** id of the pending ghost to apply or dismiss */
  ghost: string | null;
  /** preset and layers can be changed */
  options: boolean;
}

export function panelControls(s: RoutePanelState): RouteControls {
  const phase = phaseOf(s);
  const idle = phase === "idle" || phase === "finished" || phase === "error";
  return {
    start: idle,
    stop: phase === "running",
    decide: phase === "decide",
    ghost: phase === "finished" && s.job?.ghost && !s.resolved ? s.job.ghost : null,
    options: idle,
  };
}

/** A pushed event folded into the state; events of another board change nothing. */
export function applyEvent(s: RoutePanelState, ev: RouteEvent): RoutePanelState {
  if (ev.file !== s.file) return s;
  const fresh = !s.job || s.job.id !== ev.job;
  const base: RouteJob = fresh
    ? { id: ev.job, file: ev.file, state: ev.state, preset: "", layers: [], lines: [], routed: null, unrouted: null, open_nets: [], tracks: null, vias: null, ghost: null, note: "", error: "", partial: false, elapsed_s: 0 }
    : s.job!;
  const job: RouteJob = { ...base, state: ev.state };
  if (ev.line !== undefined) job.lines = [...base.lines, ev.line].slice(-LINES_SHOWN);
  for (const key of ["note", "error", "ghost", "routed", "unrouted", "open_nets", "partial"] as const) {
    if (ev[key] !== undefined) (job as unknown as Record<string, unknown>)[key] = ev[key];
  }
  return { ...s, job, message: "", resolved: fresh ? "" : s.resolved };
}

/** One line on how a run ended (empty while it runs or before the first). */
export function resultLine(job: RouteJob | null): string {
  if (!job || job.routed === null || job.unrouted === null) return "";
  const how = job.state === "stopped" || job.state === "kept" ? "stopped" : "finished";
  const layers = job.layers.length ? ` on ${job.layers.join(", ")}` : "";
  if (!job.routed && !job.unrouted) return `${job.preset || "run"}${layers} ${how}: nothing to route, every connection is made`;
  const open = job.open_nets?.length ? ` (open: ${job.open_nets.join(", ")})` : "";
  return `${job.preset || "run"}${layers} ${how}: ${job.routed} connection${job.routed === 1 ? "" : "s"} routed, ${job.unrouted} left${open}`;
}

export interface RouteHost {
  file(): string;
  /** the board changed on disk (a ghost was applied): load it again */
  reload(): void;
  toast(text: string, bad?: boolean): void;
  opened?(): void;
}

const why = (err: unknown) => (err instanceof ApiError || err instanceof Error ? err.message : String(err));

/** The preset a board starts with: 2-layer boards balanced, multilayer ones on every layer. */
export function defaultPreset(copper: string[], presets: { name: string }[]): string {
  const want = copper.length > 2 ? "multilayer-planes" : "balanced-2-layer";
  return presets.some((p) => p.name === want) ? want : presets[0]?.name || want;
}

export class AutoroutePanel {
  private state: RoutePanelState = emptyState("");
  private presets: RoutePreset[] = [];
  private copper: string[] = [];
  private preset = "balanced-2-layer";
  private picked = false; // the user chose a preset: keep it
  private layers: string[] | null = null;
  private busy = false;

  constructor(private el: HTMLElement, private host: RouteHost) {
    el.classList.add("route");
    el.addEventListener("click", (e) => {
      const t = (e.target as HTMLElement).closest<HTMLElement>("[data-route]");
      if (!t || (t as HTMLButtonElement).disabled) return;
      const act = t.dataset.route!;
      if (act === "close") this.close();
      else if (act === "start") void this.start();
      else if (act === "stop" || act === "keep" || act === "discard") void this.act(act);
      else if (act === "apply" || act === "dismiss") void this.resolve(act);
    });
    el.addEventListener("change", (e) => {
      const t = e.target as HTMLInputElement | HTMLSelectElement;
      if (t.matches("[data-route-preset]")) {
        this.preset = t.value;
        this.picked = true;
        this.layers = null; // the preset's own layers
        this.render();
      } else if (t.matches("[data-route-layer]")) {
        this.layers = [...this.el.querySelectorAll<HTMLInputElement>("[data-route-layer]")].filter((c) => c.checked).map((c) => c.value);
      }
    });
  }

  get isOpen(): boolean {
    return !this.el.hidden;
  }

  toggle(): void {
    if (this.isOpen) this.close();
    else void this.open();
  }

  close(): void {
    this.el.hidden = true;
  }

  /** Show the panel for the open board, with a run that is already going on. */
  async open(): Promise<void> {
    const file = this.host.file();
    this.el.hidden = false;
    this.host.opened?.();
    if (this.state.file !== file) this.state = emptyState(file);
    this.render();
    try {
      const [p, st] = await Promise.all([autoroutePresets(file), autorouteStatus(file)]);
      this.presets = p.presets;
      this.copper = p.copper;
      // a 4, 6 or 8 layer board routes on all its layers unless the user picks otherwise
      if (!this.picked) this.preset = defaultPreset(this.copper, this.presets);
      if (!this.presets.some((x) => x.name === this.preset)) this.preset = this.presets[0]?.name || "";
      if (st.job) {
        this.state = { ...this.state, job: st.job };
        if (st.job.preset && phaseOf(this.state) !== "idle") this.preset = st.job.preset;
      }
    } catch (err) {
      this.state = { ...this.state, message: why(err) };
    }
    this.render();
  }

  /** The board shown changed: another board's run is not this panel's. */
  setFile(file: string): void {
    if (file === this.state.file) return;
    this.state = emptyState(file);
    this.layers = null;
    if (this.isOpen) void this.open();
  }

  onEvent(ev: RouteEvent): void {
    const next = applyEvent(this.state, ev);
    if (next === this.state) return;
    const ended = next.job && this.state.job?.state !== next.job.state && ["finished", "error", "stopped"].includes(next.job.state);
    this.state = next;
    if (this.isOpen) this.render();
    if (ended && next.job!.state === "finished") void this.refresh(); // counts, tracks, layers of the result
  }

  private async refresh(): Promise<void> {
    try {
      const st = await autorouteStatus(this.state.file);
      if (st.job && st.job.id === this.state.job?.id) {
        this.state = { ...this.state, job: st.job };
        if (this.isOpen) this.render();
      }
    } catch {
      // the pushed state stays
    }
  }

  private chosenLayers(): string[] {
    return this.layers ?? this.presets.find((p) => p.name === this.preset)?.layers ?? [];
  }

  private async start(): Promise<void> {
    if (this.busy) return;
    this.busy = true;
    const file = this.state.file;
    try {
      const out = await autorouteStart(file, this.preset, this.chosenLayers());
      this.state = { file, job: out.job, message: "", resolved: "" };
    } catch (err) {
      this.state = { ...this.state, message: why(err) };
    } finally {
      this.busy = false;
    }
    this.render();
  }

  private async act(action: "stop" | "keep" | "discard"): Promise<void> {
    if (this.busy) return;
    this.busy = true;
    try {
      const out = await autorouteAction(this.state.file, action);
      this.state = { ...this.state, job: out.job, message: "" };
    } catch (err) {
      this.state = { ...this.state, message: why(err) };
    } finally {
      this.busy = false;
    }
    this.render();
  }

  private async resolve(action: "apply" | "dismiss"): Promise<void> {
    const id = panelControls(this.state).ghost;
    if (!id || this.busy) return;
    this.busy = true;
    try {
      await chatGhost(id, action);
      this.state = { ...this.state, resolved: action === "apply" ? "applied" : "dismissed", message: "" };
      if (action === "apply") {
        this.host.reload();
        this.host.toast("Routed copper applied — one undo step");
      }
    } catch (err) {
      this.state = { ...this.state, message: why(err) };
    } finally {
      this.busy = false;
    }
    this.render();
  }

  private render(): void {
    const s = this.state;
    const c = panelControls(s);
    const phase = phaseOf(s);
    const job = s.job;
    const chosen = this.chosenLayers();
    const preset = this.presets.find((p) => p.name === this.preset);
    const dis = (on: boolean) => (on ? "" : " disabled");
    const status: Record<RoutePhase, string> = { idle: "ready", running: "routing…", stopping: "stopping…", decide: "stopped — keep or discard", finished: "finished", error: "failed" };
    let foot = "";
    if (s.message) foot += `<div class="rt-msg bad" role="alert">${esc(s.message)}</div>`;
    if (phase === "error") foot += `<div class="rt-msg bad" role="alert">${esc(job?.error || "the run failed")}</div>`;
    const line = resultLine(job);
    if (line && phase !== "running" && phase !== "stopping") foot += `<div class="rt-msg">${esc(line)}</div>`;
    if (job?.note && phase !== "running" && phase !== "error") foot += `<div class="rt-msg sub">${esc(job.note)}</div>`;
    if (c.decide) foot += `<div class="rt-acts"><button class="btn primary" data-route="keep">Keep the partial result</button><button class="btn" data-route="discard">Discard</button></div>`;
    if (c.ghost) foot += `<div class="rt-acts"><button class="btn primary" data-route="apply">Apply to the board</button><button class="btn" data-route="dismiss">Dismiss</button></div>`;
    if (s.resolved) foot += `<div class="rt-msg sub">${s.resolved === "applied" ? "Applied to the board (undo takes it back)." : "Dismissed: the board is unchanged."}</div>`;
    this.el.innerHTML = `<div class="rt-head"><b>Autorouter</b> <span class="rt-state ${phase}">${status[phase]}</span>${job && (phase === "running" || phase === "stopping") ? ` <span class="sub">${esc(job.preset)}</span>` : ""}
        <button class="close" data-route="close" title="Close" aria-label="Close">×</button></div>
      <div class="rt-opts">
        <label>Preset <select data-route-preset${dis(c.options)}>${this.presets.map((p) => `<option value="${esc(p.name)}"${p.name === this.preset ? " selected" : ""}>${esc(p.label)}</option>`).join("")}</select></label>
        <fieldset class="rt-layers"${dis(c.options)}><legend>Layers</legend>${this.copper.map((l) => `<label><input type="checkbox" data-route-layer value="${esc(l)}"${chosen.includes(l) ? " checked" : ""}> ${esc(l)}</label>`).join("")}</fieldset>
        ${preset ? `<span class="sub">${preset.options.passes} passes, via cost ${preset.options.via_costs}${preset.max_layers ? `, up to ${preset.max_layers} layer${preset.max_layers === 1 ? "" : "s"}` : ""}</span>` : ""}
        <span class="spacer"></span>
        <button class="btn primary" data-route="start"${dis(c.start && !!this.presets.length)}>Start</button>
        ${c.stop || phase === "stopping" ? `<button class="btn" data-route="stop"${dis(c.stop)}>Stop</button>` : ""}
      </div>
      <pre class="rt-log" aria-live="polite" aria-label="Router output">${esc((job?.lines || []).join("\n"))}</pre>
      ${foot}`;
    const log = this.el.querySelector(".rt-log") as HTMLElement;
    log.scrollTop = log.scrollHeight;
  }
}
