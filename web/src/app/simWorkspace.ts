// Simulation workspace: draw a circuit (a .kicad_sch with Simulation_SPICE
// parts) like in the schematic editor, probe wires and parts, pick an
// analysis, run ngspice and read the waveforms in the plot dock. Probed nets
// take their trace colour on the canvas; call-outs show the value under the
// plot cursor (or the operating point). Plain SPICE decks still open in a
// text editor (deck mode).

import {
  ApiError, CLIENT_ID, Command, DocChanged, fetchSchematic, sendCommands, simDeck, simDecks, simNew,
  simResult, simRun, simSave, simSchematicRun, symbolPreview,
} from "../api/client";
import type { DeckInfo, Pt, SchDocument, SimResult, SimTrace, SymbolItem } from "../api/types";
import { CanvasMeasurer } from "../core/text";
import { SchEditor } from "../sch/editor";
import type { Tag } from "../sch/render";
import type { Hit } from "../sch/scene";
import { PALETTE, PALETTE_GROUPS } from "../sim/palette";
import { editableParams, formatParams, paramLabel, parseParams, simFields, valueIsModel } from "../sim/params";
import { Plot, PlotData, si } from "../sim/plot";
import {
  addProbe, defaultProbes, isGround, matches, netAnchor, partAnchor, Probe, PROBE_COLORS, probeFor, probeKey, probeLabel, ProbeTool,
} from "../sim/probes";
import { choicesPayload, ModelChoiceDialog, modelSummary, Picks, rememberStandins } from "../sim/models";
import { FirmwarePanel } from "./simFirmware";
import { LastRun, RERUN_KEY, rerunAnalysis, unreadableHint } from "../sim/rerun";
import type { AppContext, Workspace } from "./context";
import { diffSchematic } from "./diff";

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

type Analysis = "tran" | "ac" | "dc" | "op" | "deck";
type Mode = "circuit" | "deck";
interface Settings {
  an: Analysis;
  params: Record<string, Record<string, string>>;
}

const STORE = "netloom.sim.";
function load<T>(key: string, fallback: T): T {
  try {
    const v = localStorage.getItem(STORE + key);
    return v ? (JSON.parse(v) as T) : fallback;
  } catch {
    return fallback;
  }
}
function save(key: string, value: unknown): void {
  try {
    localStorage.setItem(STORE + key, JSON.stringify(value));
  } catch {
    // not persisted
  }
}

import { DraftSlot, textSummary } from "./autosave";

export class SimWorkspace implements Workspace {
  private draft = new DraftSlot("sim");
  private firstLoad: Promise<void> | null = null;   // the load a first show() started
  private deckSeq = 0;                               // only the newest deck read may fill the editor
  private savedText = "";              // the deck as it is on disk

  readonly id = "sim" as const;
  readonly fileKind = null;
  file = "";
  mode: Mode = "circuit";
  doc: SchDocument | null = null;
  readonly editor: SchEditor;
  private $ = <T extends HTMLElement>(sel: string) => this.el.querySelector(sel) as T;
  private plot: Plot;
  private firmware: FirmwarePanel;
  private firmwareShown = false;           // the Plot shows a firmware run, not this.result
  private analysis: Analysis = "tran";
  private result: SimResult | null = null;
  private stored = false;                           // result is a stored one (showResult): every trace shown, not just the probes
  private probes: Probe[] = [];
  private hiddenTraces = new Set<string>();
  private cursorVals = new Map<string, number | null>();
  private decks: string[] = [];
  private dirty = false;
  private loaded = false;
  private running = false;
  private rerun = 0;
  /** A live re-run asked for while a run was going: it starts when that one ends. */
  private rerunQueued = false;
  private lastRun: LastRun | null = null; // this session only
  private modelDialog = new ModelChoiceDialog(document.body);
  private standins: { file: string; picks: Picks } = { file: "", picks: {} }; // decided for this circuit

  constructor(private el: HTMLElement, private ctx: AppContext) {
    this.editor = new SchEditor(this.$<HTMLCanvasElement>(".sim-canvas"), new CanvasMeasurer(), {
      commit: (cmds, label) => this.commit(cmds, label),
      selection: (hit) => this.inspect(hit),
      wireClicked: (hit) => this.addProbeAt(hit),
      status: (t) => ctx.status(t),
      toolChanged: (name) => this.el.querySelectorAll<HTMLButtonElement>("[data-tool]").forEach((b) => b.classList.toggle("sel", b.dataset.tool === name)),
      openSheet: () => undefined,
      askText: (at, ph) => ctx.askText(this.stagePoint(this.editor.vp.toScreen(at)), ph),
      preview: (libId, unit) => symbolPreview(libId, unit),
    });
    this.editor.onCursor = (p) => ctx.cursor(p);
    this.editor.onZoom = (s) => ctx.zoom(s);
    this.editor.active = false;
    this.plot = new Plot(this.$<HTMLCanvasElement>(".plot canvas"));
    this.plot.onReadout = (x, vals) => this.readout(x, vals);
    this.firmware = new FirmwarePanel(this.$(".fw"), {
      circuit: () => (this.mode === "circuit" && this.file.endsWith(".kicad_sch") ? this.file : null),
      showPlot: (data) => {
        this.firmwareShown = true;
        this.plot.set(data, false);
        this.$(".readout").textContent = "";
      },
    });
    this.buildPalette();
    this.bind();
    this.setAnalysis("tran");
  }

  // ---- wiring --------------------------------------------------------------- //

  private bind(): void {
    const probe = new ProbeTool(this.editor, (hit) => this.toggleProbeAt(hit));
    this.el.querySelectorAll<HTMLButtonElement>("[data-tool]").forEach((b) =>
      b.addEventListener("click", () => {
        if (b.dataset.tool === "probe") this.editor.useTool(probe, "probe");
        else this.editor.use(b.dataset.tool as "select" | "wire" | "label");
      }),
    );
    this.probeTool = () => this.editor.useTool(probe, "probe");
    this.$("[data-act=undo]").addEventListener("click", () => this.undo());
    this.$("[data-act=redo]").addEventListener("click", () => this.redo());
    this.$<HTMLSelectElement>(".sim-file").addEventListener("change", (e) => void this.open((e.target as HTMLSelectElement).value));
    this.$(".sim-new").addEventListener("click", () => void this.create("empty"));
    this.$(".sim-example").addEventListener("click", () => void this.create("rc"));
    this.$(".deck-save").addEventListener("click", () => void this.saveDeck());
    this.$(".run").addEventListener("click", () => void this.run());
    this.el.querySelectorAll<HTMLButtonElement>("[data-an]").forEach((b) =>
      b.addEventListener("click", () => {
        this.setAnalysis(b.dataset.an as Analysis);
        this.storeSettings();
      }),
    );
    this.el.querySelectorAll<HTMLInputElement>("[data-params] input, [data-params] select").forEach((i) => {
      i.addEventListener("change", () => this.storeSettings());
      i.addEventListener("keydown", (e) => {
        if (e.key === "Enter") void this.run();
      });
    });
    // side panel tabs
    this.el.querySelectorAll<HTMLButtonElement>("[data-side]").forEach((b) =>
      b.addEventListener("click", () => this.side(b.dataset.side!)),
    );
    // traces: visibility, hover = highlight the net, × = remove the probe
    const traces = this.$(".traces");
    traces.addEventListener("change", (e) => {
      const t = e.target as HTMLInputElement;
      if (!t.dataset.trace) return;
      if (t.checked) this.hiddenTraces.delete(t.dataset.trace);
      else this.hiddenTraces.add(t.dataset.trace);
      this.plotResult(true);
    });
    traces.addEventListener("click", (e) => {
      const x = (e.target as HTMLElement).closest<HTMLElement>("[data-unprobe]");
      if (x) this.removeProbe(x.dataset.unprobe!);
    });
    traces.addEventListener("mouseover", (e) => {
      const row = (e.target as HTMLElement).closest<HTMLElement>("[data-net]");
      this.editor.highlightNet(row ? Number(row.dataset.net) : null);
    });
    traces.addEventListener("mouseleave", () => this.editor.highlightNet(null));
    this.$<HTMLInputElement>(".show-phase").addEventListener("change", () => this.plotResult(true));
    // deck editor
    const editor = this.$<HTMLTextAreaElement>(".deck-text");
    editor.addEventListener("input", () => {
      this.dirty = true;
      this.gutter();
      const file = this.file;
      this.draft.change(file, () => ({ data: { text: editor.value }, file, summary: textSummary(editor.value, this.savedText) }));
    });
    editor.addEventListener("scroll", () => (this.$(".gutter").scrollTop = editor.scrollTop));
    editor.addEventListener("keydown", (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key === "s") {
        e.preventDefault();
        void this.saveDeck();
      } else if (e.key === "Tab") {
        e.preventDefault();
        editor.setRangeText("  ", editor.selectionStart, editor.selectionEnd, "end");
      }
    });
    // inspector edits
    const insp = this.$(".sim-insp");
    insp.addEventListener("change", (e) => {
      const t = e.target as HTMLInputElement;
      if (t.dataset.field || t.dataset.param !== undefined) this.applyFields();
    });
    insp.addEventListener("keydown", (e) => {
      if (e.key === "Enter") (e.target as HTMLElement).blur();
    });
    insp.addEventListener("click", (e) => {
      const b = (e.target as HTMLElement).closest<HTMLElement>("[data-do]");
      if (!b) return;
      const sel = this.editor.state.selected;
      if (b.dataset.do === "close") this.editor.select(null);
      else if (b.dataset.do === "focus") this.editor.focusRef(b.dataset.ref!);
      else if (b.dataset.do === "texts" && sel?.sym) void this.commit([{ op: "reset-fields", uuid: sel.uuid }], `${sel.sym.ref}: texts re-placed`);
      else if (b.dataset.do === "probe" && sel) this.toggleProbeAt(sel);
      else if (b.dataset.do === "rotate" && sel?.sym) void this.commit([{ op: "rotate-symbol", uuid: sel.uuid, angle: 90 }], `rotated ${sel.sym.ref}`);
      else if (b.dataset.do === "delete" && sel) {
        void this.commit([{ op: "delete", uuids: [sel.uuid] }], "deleted");
        this.editor.select(null);
      }
    });
    // dock resize
    const split = this.$(".sim-split");
    split.addEventListener("pointerdown", (e) => {
      split.setPointerCapture(e.pointerId);
      const top = this.el.getBoundingClientRect().top;
      const total = this.el.clientHeight;
      const move = (ev: PointerEvent) => {
        const h = Math.min(Math.max(total - (ev.clientY - top), 120), total - 160);
        this.el.style.setProperty("--dock-h", `${h}px`);
        this.plot.draw();
      };
      const up = () => {
        split.removeEventListener("pointermove", move);
        split.removeEventListener("pointerup", up);
        save("dock", this.el.style.getPropertyValue("--dock-h"));
      };
      split.addEventListener("pointermove", move);
      split.addEventListener("pointerup", up);
    });
    const dock = load<string>("dock", "");
    if (dock) this.el.style.setProperty("--dock-h", dock);
    new ResizeObserver(() => this.plot.draw()).observe(this.$(".plot"));
  }

  private probeTool: () => void = () => undefined;

  private buildPalette(): void {
    const box = this.$(".sim-palette");
    box.innerHTML = PALETTE_GROUPS.map(
      (g) => `<div class="pal-group">${esc(g.title)}</div>` +
        g.items.map((it) => `<button class="pal-item" data-lib="${esc(it.libId)}" title="${esc(it.hint)}">${esc(it.label)}${it.key ? ` <kbd>${it.key.toUpperCase()}</kbd>` : ""}</button>`).join(""),
    ).join("");
    box.addEventListener("click", (e) => {
      const b = (e.target as HTMLElement).closest<HTMLElement>("[data-lib]");
      if (b) void this.place(b.dataset.lib!);
    });
  }

  private async place(libId: string): Promise<void> {
    if (this.mode !== "circuit" || !this.doc) {
      this.ctx.toast("open or create a circuit first", true);
      return;
    }
    const item = PALETTE.find((p) => p.libId === libId);
    try {
      const preview: SymbolItem = await symbolPreview(libId);
      this.editor.place(preview, libId, item?.value ? { value: item.value } : {});
    } catch (err) {
      this.ctx.toast(`${libId}: ${err instanceof Error ? err.message : err}`, true);
    }
  }

  private side(name: string): void {
    this.el.querySelectorAll<HTMLButtonElement>("[data-side]").forEach((b) => b.classList.toggle("sel", b.dataset.side === name));
    this.el.querySelectorAll<HTMLElement>("[data-pane]").forEach((p) => (p.hidden = p.dataset.pane !== name));
    if (name === "firmware") void this.firmware.open();
  }

  /** Canvas-relative screen point -> point in the app stage (overlays). */
  private stagePoint(p: Pt): Pt {
    const c = this.$(".sim-canvas").getBoundingClientRect();
    const stage = this.el.parentElement!.getBoundingClientRect();
    return [p[0] + c.left - stage.left, p[1] + c.top - stage.top];
  }

  // ---- files ------------------------------------------------------------------ //

  private async refreshFiles(): Promise<void> {
    try {
      const out = await simDecks();
      this.decks = out.decks;
      if (!out.ngspice) this.ctx.toast("ngspice is not installed — brew install ngspice", true);
    } catch {
      this.decks = [];
    }
    this.renderFiles();
  }

  private renderFiles(): void {
    const sel = this.$<HTMLSelectElement>(".sim-file");
    const circuits = this.ctx.files("sch").map((f) => f.path);
    // simulation circuits first
    circuits.sort((a, b) => Number(!a.startsWith("sim/")) - Number(!b.startsWith("sim/")) || a.localeCompare(b));
    const group = (label: string, items: string[]) => {
      const g = document.createElement("optgroup");
      g.label = label;
      items.forEach((f) => g.append(new Option(f, f)));
      return g;
    };
    sel.replaceChildren(group("Circuits", circuits), ...(this.decks.length ? [group("SPICE decks", this.decks)] : []));
    sel.value = this.file;
  }

  unsaved(): string | null {
    return this.dirty ? `The deck ${this.file || "in the simulation view"}` : null;
  }

  private async open(file: string): Promise<void> {
    if (!file || file === this.file) return;
    if (this.dirty && !window.confirm("Discard unsaved deck changes?")) {
      this.$<HTMLSelectElement>(".sim-file").value = this.file;
      return;
    }
    if (this.dirty) this.draft.saved(this.file);     // thrown away on purpose
    this.dirty = false;
    this.file = file;
    this.result = null;
    this.stored = false;
    this.hiddenTraces.clear();
    this.cursorVals.clear();
    save("file", file);
    const deck = !file.endsWith(".kicad_sch");
    this.setMode(deck ? "deck" : "circuit");
    const st = load<Settings | null>(`settings:${file}`, null);
    this.restoreSettings(st);
    this.probes = load<Probe[]>(`probes:${file}`, []);
    this.plotResult(false);
    this.results();
    if (deck) await this.openDeck(file);
    else await this.loadCircuit(false);
    this.renderFiles();
  }

  private setMode(mode: Mode): void {
    this.mode = mode;
    this.el.classList.toggle("deck-mode", mode === "deck");
    this.$(".sim-deck").hidden = mode !== "deck";
    this.editor.active = mode === "circuit" && !this.el.hidden;
    if (mode === "deck") this.$(".sim-insp").hidden = true;
    this.$(".sim-empty").hidden = true;
  }

  private async loadCircuit(keepView: boolean): Promise<void> {
    try {
      this.applyDoc(await fetchSchematic(this.file), keepView);
    } catch (err) {
      this.ctx.toast(`circuit: ${err instanceof ApiError ? err.message : err}`, true);
    }
  }

  private applyDoc(doc: SchDocument, keepView: boolean): void {
    this.doc = doc;
    this.editor.setDocument(doc, keepView);
    if (!keepView && !doc.symbols.length && !doc.wires.length) {
      // an empty sheet would fit the whole page: start at a working zoom
      const c = this.$(".sim-canvas");
      if (this.editor.vp.fit([35, 35, 105, 85], c.clientWidth, c.clientHeight)) this.ctx.zoom(this.editor.vp.scale);
      this.editor.redraw();
    }
    this.sources();
    this.decorate();
    const parts = doc.symbols.filter((s) => !s.power).length;
    this.ctx.meta("sim", `${parts} parts, ${doc.nets.filter((n) => !isGround(n.name)).length} nodes`, doc.rev.slice(0, 8));
  }

  private async create(template: "empty" | "rc"): Promise<void> {
    let name: string | null;
    if (template === "rc") {
      const taken = new Set(this.ctx.files("sch").map((f) => f.path));
      let n = 1;
      name = "rc_lowpass";
      while (taken.has(`sim/${name}.kicad_sch`)) name = `rc_lowpass_${++n}`;
    } else {
      const b = this.$(".sim-new").getBoundingClientRect();
      const stage = this.el.parentElement!.getBoundingClientRect();
      name = await this.ctx.askText([b.left - stage.left, b.bottom - stage.top + 40], "circuit name → sim/<name>.kicad_sch");
    }
    if (!name) return;
    try {
      const out = await simNew(name.trim(), template);
      await this.ctx.reloadProject();
      if (template === "rc") {
        save(`settings:${out.file}`, { an: "tran", params: { tran: { step: "10u", stop: "5m", start: "0" } } });
        save(`probes:${out.file}`, [{ kind: "v", net: "/in" }, { kind: "v", net: "/out" }]);
      }
      await this.open(out.file);
      if (template === "rc") void this.run();
      else this.ctx.toast("new circuit — add parts from the palette, then a ground");
    } catch (err) {
      this.ctx.toast(`could not create: ${err instanceof Error ? err.message : err}`, true);
    }
  }

  // ---- editing ---------------------------------------------------------------- //

  async commit(cmds: Command[], label: string): Promise<Record<string, unknown>[] | null> {
    try {
      const out = await sendCommands<SchDocument>("sch", this.file, cmds);
      this.applyDoc(out.document, true);
      this.inspect(this.editor.state.selected);
      this.ctx.status(label);
      this.liveRun();
      return out.results;
    } catch (err) {
      this.ctx.toast(`edit failed: ${err instanceof Error ? err.message : err}`, true);
      this.editor.redraw();
      return null;
    }
  }

  undo(): void {
    if (this.mode === "circuit") void this.commit([{ op: "undo" }], "undo");
  }

  redo(): void {
    if (this.mode === "circuit") void this.commit([{ op: "redo" }], "redo");
  }

  /** Re-simulate after an edit when "live" is on and there is something to compare. */
  private liveRun(): void {
    if (!this.result || !this.$<HTMLInputElement>(".auto-run").checked) return;
    clearTimeout(this.rerun);
    this.rerun = window.setTimeout(() => void this.run(true), 250);
  }

  private inspect(hit: Hit | null): void {
    const el = this.$(".sim-insp");
    const doc = this.doc;
    if (this.mode !== "circuit") {
      el.hidden = true;
      return;
    }
    el.hidden = false;
    if (!doc) {
      el.innerHTML = '<div class="sub">open or create a circuit</div>';
      return;
    }
    if (!hit) {
      const parts = doc.symbols.filter((s) => !s.power).sort((a, b) => a.ref.localeCompare(b.ref, undefined, { numeric: true }));
      el.innerHTML = `<h2>${esc(this.file.split("/").pop())}</h2><div class="sub">${parts.length} parts, ${this.probes.length} probes</div>
        <div class="sub hint">Click a part to edit its value or source; P probes a wire (voltage) or a part (current).</div>
        <h3>Parts</h3><table class="pins">${parts.map((s) => `<tr><td><a class="link" data-do="focus" data-ref="${esc(s.ref)}">${esc(s.ref)}</a></td><td>${esc(s.value)}</td></tr>`).join("")}</table>`;
      return;
    }
    const probe = probeFor(doc, hit);
    const probed = probe && this.probes.some((p) => probeKey(p) === probeKey(probe));
    const probeBtn = probe
      ? `<button class="btn" data-do="probe">${probed ? "Remove probe" : `Plot ${probeLabel(probe)}`}</button>`
      : "";
    let html = '<button class="close" data-do="close" title="Close (Esc)">×</button>';
    if (hit.sym && hit.kind === "symbol") {
      const sym = hit.sym;
      const sim = simFields(sym.fields);
      const opI = this.result?.op_refs?.[sym.ref];
      html += `<h2>${esc(sym.ref)}</h2><div class="sub mono">${esc(sym.lib_id)}</div>`;
      if (!sym.power) {
        html += `<h3>Value</h3>`;
        const value = sym.fields.find((f) => f.name === "Value")?.text ?? "";
        if (valueIsModel(sym.ref, sim) || !sim.params) {
          html += `<label class="field"><span>${sim.device === "V" ? "volts" : sim.device === "I" ? "amps" : "value"}</span>
            <input class="mono" data-field="Value" value="${esc(value)}" spellcheck="false"></label>`;
        }
        if (sim.params || (sim.device && !valueIsModel(sym.ref, sim))) {
          const params = editableParams(sim.type, parseParams(sim.params));
          html += `<div class="sub">${esc([sim.device, sim.type].filter(Boolean).join(", "))}</div>` +
            params.map(([k, v]) => `<label class="field"><span>${esc(paramLabel(sim.type, k))}</span>
              <input class="mono" data-param="${esc(k)}" value="${esc(v)}" spellcheck="false"></label>`).join("") +
            `<details><summary class="sub">raw Sim.Params</summary><input class="mono raw" data-field="Sim.Params" value="${esc(sim.params)}" spellcheck="false"></details>`;
        }
        if (!sim.hasModel && !/^[RCL]\d/i.test(sym.ref)) {
          html += `<div class="warn">no simulation model — ngspice will see “${esc(value)}”. Use a part from the palette or set Sim.* fields.</div>`;
        }
        if (opI !== undefined && opI !== null) html += `<h3>Operating point</h3><div class="mono">I = ${esc(si(opI, "A"))}</div>`;
      }
      html += `<div class="actions">${probeBtn}<button class="btn" data-do="rotate">Rotate</button><button class="btn" data-do="texts" title="Put reference and value back where the library places them">Re-place texts</button><button class="btn" data-do="delete">Delete</button></div>`;
    } else if (hit.net !== null) {
      const net = doc.nets.find((n) => n.id === hit.net);
      const v = this.result?.op_nets?.[String(hit.net)];
      html += `<h2>${esc(net?.name.replace(/^\//, "") || "net")}</h2><div class="sub">${net?.pins.length ?? 0} pins${net && isGround(net.name) ? ", ground (0 V)" : ""}</div>`;
      if (v !== undefined && v !== null) html += `<h3>Operating point</h3><div class="mono">V = ${esc(si(v, "V"))}</div>`;
      html += `<div class="actions">${probeBtn}${hit.kind === "wire" || hit.kind === "label" ? '<button class="btn" data-do="delete">Delete</button>' : ""}</div>`;
    } else {
      return this.inspect(null);
    }
    el.innerHTML = html;
    el.hidden = false;
  }

  /** Inspector inputs -> one set-fields batch. */
  private applyFields(): void {
    const sel = this.editor.state.selected;
    if (!sel?.sym) return;
    const insp = this.$(".sim-insp");
    const fields: Record<string, string> = {};
    insp.querySelectorAll<HTMLInputElement>("[data-field]").forEach((i) => (fields[i.dataset.field!] = i.value.trim()));
    const params = [...insp.querySelectorAll<HTMLInputElement>("[data-param]")].map((i) => [i.dataset.param!, i.value.trim()] as [string, string]);
    const sim = simFields(sel.sym.fields);
    if (params.length) {
      const raw = fields["Sim.Params"];
      // the raw box wins when the user edited it
      fields["Sim.Params"] = raw !== undefined && raw !== sim.params ? raw : formatParams(params);
    }
    const changed = Object.fromEntries(Object.entries(fields).filter(([k, v]) => (sel.sym!.fields.find((f) => f.name === k)?.text ?? "") !== v));
    if (!Object.keys(changed).length) return;
    if ("Value" in changed && !changed.Value) {
      this.ctx.toast("the value cannot be empty", true);
      return;
    }
    void this.commit([{ op: "set-fields", uuid: sel.uuid, fields: changed }], `${sel.sym.ref}: ${Object.keys(changed).join(", ")}`);
  }

  // ---- probes ------------------------------------------------------------------ //

  private toggleProbeAt(hit: Hit): void {
    if (!this.doc) return;
    const p = probeFor(this.doc, hit);
    if (!p) {
      this.ctx.toast("nothing to probe there (ground is 0 V)");
      return;
    }
    const key = probeKey(p);
    if (this.probes.some((x) => probeKey(x) === key)) this.removeProbe(key);
    else {
      this.probes.push(p);
      this.hiddenTraces.delete(key);
      this.probesChanged(p.kind === "i");
    }
  }

  /** A click on a wire plots its net; a net that is already probed stays as it is. */
  private addProbeAt(hit: Hit): void {
    if (this.mode !== "circuit" || !this.doc) return;
    const p = probeFor(this.doc, hit);
    if (!p) return;
    const list = addProbe(this.probes, p);
    if (list === this.probes) return;
    this.probes = list;
    this.hiddenTraces.delete(probeKey(p));
    this.probesChanged(false);
  }

  private removeProbe(key: string): void {
    this.probes = this.probes.filter((p) => probeKey(p) !== key);
    this.probesChanged(false);
  }

  private probesChanged(needsRun: boolean): void {
    save(`probes:${this.file}`, this.probes);
    // a new current probe needs a run (ngspice only saves requested currents)
    const missing = needsRun && this.result && !this.result.traces.some((t) => this.probes.some((p) => p.kind === "i" && matches(p, t)));
    if (missing) this.liveRun();
    this.plotResult(true);
    this.inspect(this.editor.state.selected);
  }

  /** The probes in effect: the user's, else the named nets. */
  private activeProbes(): Probe[] {
    return this.probes.length || !this.doc ? this.probes : defaultProbes(this.doc);
  }

  private colorOf(p: Probe): string {
    const list = this.activeProbes();
    const i = list.findIndex((x) => probeKey(x) === probeKey(p));
    return PROBE_COLORS[(i < 0 ? 0 : i) % PROBE_COLORS.length];
  }

  /** Net colours + call-outs on the canvas. */
  private decorate(): void {
    const doc = this.doc;
    const st = this.editor.state;
    st.netColors = new Map();
    st.tags = [];
    if (!doc) return;
    const r = this.result;
    const isOp = !!r?.op;
    for (const p of this.activeProbes()) {
      const color = this.colorOf(p);
      const key = probeKey(p);
      if (this.hiddenTraces.has(key)) continue;
      let at: Pt | null = null;
      let value: number | null | undefined;
      let unit = "V";
      if (p.kind === "v") {
        const net = doc.nets.find((n) => n.name === p.net);
        if (!net) continue;
        st.netColors.set(net.id, color);
        at = netAnchor(doc, net.id);
        value = isOp ? r!.op_nets?.[String(net.id)] : this.cursorVals.get(key);
      } else {
        at = partAnchor(doc, p.ref);
        unit = "A";
        value = isOp ? r!.op_refs?.[p.ref] : this.cursorVals.get(key);
      }
      if (!at) continue;
      const trace = r?.traces.find((t) => matches(p, t));
      const text = value === undefined || value === null ? probeLabel(p) : trace?.db ? `${value.toFixed(2)} dB` : si(value, unit);
      st.tags.push({ at, text, color } satisfies Tag);
    }
    // operating point: every node gets its voltage
    if (isOp && r?.op_nets) {
      for (const n of doc.nets) {
        if (isGround(n.name) || st.netColors.has(n.id)) continue;
        const v = r.op_nets[String(n.id)];
        const at = netAnchor(doc, n.id);
        if (at && v !== undefined && v !== null) st.tags.push({ at, text: si(v, "V"), color: "#8a8f98" });
      }
    }
    this.editor.redraw();
  }

  // ---- analysis ------------------------------------------------------------------ //

  private setAnalysis(a: Analysis): void {
    this.analysis = a;
    this.el.querySelectorAll<HTMLButtonElement>("[data-an]").forEach((b) => b.classList.toggle("sel", b.dataset.an === a));
    this.el.querySelectorAll<HTMLElement>("[data-params]").forEach((p) => (p.hidden = p.dataset.params !== a));
  }

  private storeSettings(): void {
    if (!this.file) return;
    const params: Settings["params"] = {};
    this.el.querySelectorAll<HTMLElement>("[data-params]").forEach((box) => {
      const vals: Record<string, string> = {};
      box.querySelectorAll<HTMLInputElement>("input[name], select[name]").forEach((i) => (vals[i.name] = i.value));
      params[box.dataset.params!] = vals;
    });
    save(`settings:${this.file}`, { an: this.analysis, params } satisfies Settings);
  }

  private restoreSettings(st: Settings | null): void {
    for (const [an, vals] of Object.entries(st?.params || {})) {
      for (const [name, v] of Object.entries(vals)) {
        const i = this.el.querySelector<HTMLInputElement>(`[data-params=${an}] [name=${name}]`);
        if (i && i.tagName === "INPUT") i.value = v;
      }
    }
    this.setAnalysis(st?.an || (this.mode === "deck" ? "deck" : "tran"));
    this.pendingSource = st?.params?.dc?.source || "";
  }

  private pendingSource = "";

  /** DC sweep sources: the circuit's V/I sources (or the deck's). */
  private sources(info?: DeckInfo): void {
    const sel = this.$<HTMLSelectElement>("[data-params=dc] [name=source]");
    const list = info
      ? info.sources
      : (this.doc?.symbols || []).filter((s) => /^[VI]\d/i.test(s.ref) || ["V", "I"].includes(simFields(s.fields).device)).map((s) => s.ref);
    const keep = sel.value || this.pendingSource;
    sel.replaceChildren(...list.map((s) => new Option(s, s)));
    if (list.includes(keep)) sel.value = keep;
  }

  private params(): Record<string, unknown> {
    const get = (name: string) => (this.el.querySelector(`[data-params=${this.analysis}] [name=${name}]`) as HTMLInputElement | null)?.value;
    switch (this.analysis) {
      case "tran":
        return { type: "tran", step: get("step"), stop: get("stop"), start: get("start") };
      case "ac":
        return { type: "ac", fstart: get("fstart"), fstop: get("fstop"), ppd: Number(get("ppd") || 20) };
      case "dc":
        return { type: "dc", source: get("source"), start: get("start"), stop: get("stop"), step: get("step") };
      case "op":
        return { type: "op" };
      default:
        return { type: "deck" };
    }
  }

  /** Repeat the last analysis of this session with the settings it ran with. */
  private rerunLast(): void {
    const analysis = rerunAnalysis(this.lastRun, this.file);
    if (!analysis) this.ctx.status("nothing to re-run yet — run an analysis first");
    else void this.run(false, analysis);
  }

  /** Run `analysis`, else the form's current settings. */
  async run(quiet = false, analysis?: Record<string, unknown>): Promise<void> {
    if (this.running) {
      if (quiet) this.rerunQueued = true; // the edit made during this run still gets its result
      return;
    }
    const file = this.file;
    const btn = this.$<HTMLButtonElement>(".run");
    this.running = true;
    btn.disabled = true;
    btn.textContent = "Running…";
    try {
      const an = analysis ?? this.params();
      this.lastRun = { file: this.file, analysis: an };
      if (this.mode === "deck") {
        const text = this.$<HTMLTextAreaElement>(".deck-text").value;
        if (!text.trim()) throw new Error("the deck is empty");
        this.stored = false;
        const out = await simRun({ file: this.file || undefined, text, analysis: an });
        if (this.file !== file) return; // another file was opened meanwhile: not its result
        this.result = out;
      } else {
        if (!this.doc) throw new Error("open or create a circuit first");
        const currents = new Set(this.probes.filter((p) => p.kind === "i").map((p) => (p as { ref: string }).ref));
        if (an.type === "op") this.doc.symbols.filter((s) => !s.power).forEach((s) => currents.add(s.ref));
        if (this.standins.file !== this.file) this.standins = { file: this.file, picks: {} };
        const body = { file: this.file, analysis: an, currents: [...currents] };
        let sent = choicesPayload([], {}, this.standins.picks);
        let out = await simSchematicRun({ ...body, choices: sent });
        if (out.needs_choice) {
          // parts without a model: a blocking step, unless this is a quiet live re-run
          if (quiet) {
            this.ctx.status(`simulation: ${out.parts?.map((p) => p.ref).join(", ")} need a model choice — press Run`);
            return;
          }
          const picks = await this.modelDialog.ask(out.parts || []);
          if (!picks) {
            this.ctx.status("simulation cancelled: the previous result stays");
            return;
          }
          sent = choicesPayload(out.parts || [], picks, this.standins.picks);
          out = await simSchematicRun({ ...body, choices: sent });
          if (out.needs_choice) throw new Error(`still without a model: ${out.parts?.map((p) => p.ref).join(", ")}`);
          // an excluded part carries its flag in the file: show the document as it is now
          if (Object.values(picks).includes("exclude")) this.applyDoc(await fetchSchematic(this.file), true);
        }
        if (out.ran === false) {
          // refused (e.g. a model could not be generated): show why, keep the previous result
          const errs = Object.entries(out.generate || {})
            .filter(([, g]) => !g.ok)
            .sort((a, b) => a[0].localeCompare(b[0], undefined, { numeric: true }))
            .map(([ref, g]) => `${ref}: ${g.error || "failed"}`);
          const head = out.note || (errs.length ? "could not generate a model" : "the run was refused");
          const msg = errs.length ? `${head} — ${errs.join("; ")}` : head;
          if (quiet) this.ctx.status(`simulation: ${msg}`);
          else {
            this.ctx.toast(`simulation: ${msg}`, true);
            this.ctx.status("simulation refused: the previous result stays");
          }
          return;
        }
        if (this.file !== file) return; // another file was opened meanwhile: not its result
        this.standins = { file: this.file, picks: rememberStandins(this.standins.picks, sent) };
        this.stored = false;
        this.result = out;
      }
      this.cursorVals.clear();
      this.plotResult(true);
      this.results();
      this.decorate();
      this.inspect(this.editor.state.selected);
      const r = this.result;
      const what = r.op ? "operating point" : `${r.x?.values.length || 0} points`;
      this.ctx.status(r.ok ? `ngspice ok: ${r.directive || "file analysis"}, ${what}` : "ngspice reported errors");
      if (!r.ok) this.side("results");
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      if (quiet) this.ctx.status(`simulation: ${msg}`);
      else this.ctx.toast(`simulation: ${msg}`, true);
    } finally {
      this.running = false;
      btn.disabled = false;
      btn.textContent = "Run ▶";
      if (this.rerunQueued) {
        this.rerunQueued = false;
        if (this.file === file) this.liveRun();
      }
    }
  }

  // ---- results ---------------------------------------------------------------------- //

  /** Traces to show: in circuit mode the probed ones, in deck mode all. */
  private shown(): { t: SimTrace; key: string; label: string; color: string; probe: Probe | null }[] {
    const r = this.result;
    if (!r?.x) return [];
    if (this.mode === "deck" || this.stored) {
      return r.traces.map((t, i) => ({ t, key: t.name, label: t.name, color: PROBE_COLORS[i % PROBE_COLORS.length], probe: null }));
    }
    const out = [];
    for (const p of this.activeProbes()) {
      const t = r.traces.find((x) => matches(p, x));
      if (t) out.push({ t, key: probeKey(p), label: probeLabel(p), color: this.colorOf(p), probe: p });
    }
    return out;
  }

  private plotResult(keepRange: boolean): void {
    this.firmwareShown = false;
    const r = this.result;
    const box = this.$(".traces");
    const rows = this.shown();
    if (!r || !r.x) {
      this.plot.set(null);
      (this.$(".show-phase").parentElement as HTMLElement).hidden = true;
      box.innerHTML = r?.op
        ? '<div class="sub">operating point — values are on the circuit</div>'
        : `<div class="sub">${this.mode === "circuit" ? "Probe wires (voltage) or parts (current) with <b>P</b>, then <b>Run</b>." : "Run the deck to see its vectors."}</div>`;
      this.decorate();
      return;
    }
    const traces = rows.map(({ t, key, color }) => ({
      name: key, color, values: t.values, phase: t.phase, visible: !this.hiddenTraces.has(key),
    }));
    const vis = rows.filter((x) => !this.hiddenTraces.has(x.key));
    const units = [...new Set(vis.map((x) => x.t.unit))];
    const data: PlotData = {
      x: r.x.values, xLog: r.x.log, xUnit: r.x.unit, traces,
      showPhase: this.$<HTMLInputElement>(".show-phase").checked && vis.some((x) => x.t.phase),
      yUnit: vis.some((x) => x.t.db) ? "dB" : units.length === 1 ? units[0] || "" : "",
    };
    this.plot.set(data, keepRange);
    (this.$(".show-phase").parentElement as HTMLElement).hidden = !vis.some((x) => x.t.phase);
    const missing = this.mode === "circuit" && !this.stored ? this.activeProbes().filter((p) => !rows.some((x) => x.probe && probeKey(x.probe) === probeKey(p))) : [];
    box.innerHTML =
      (this.mode === "circuit" && !this.stored && !this.probes.length && rows.length ? '<div class="sub">named nets (probe with <b>P</b> to choose)</div>' : "") +
      rows.map(({ t, key, label, color, probe }) => `<label class="tr-row"${t.net !== null && t.net !== undefined ? ` data-net="${t.net}"` : ""}>
          <input type="checkbox" data-trace="${esc(key)}"${this.hiddenTraces.has(key) ? "" : " checked"}>
          <span class="sw" style="background:${color}"></span><span class="tr-name">${esc(label)}</span>
          <span class="tr-val" data-val="${esc(key)}"></span>${probe && this.probes.length ? `<button class="x" data-unprobe="${esc(key)}" title="Remove probe">×</button>` : ""}</label>`).join("") +
      missing.map((p) => `<div class="tr-row sub">${esc(probeLabel(p))} — run again<button class="x" data-unprobe="${esc(probeKey(p))}">×</button></div>`).join("");
    this.decorate();
  }

  private readout(x: number | null, vals: { name: string; v: number | null }[]): void {
    const r = this.result;
    if (this.firmwareShown) {
      this.$(".readout").textContent = x === null ? "" : `t = ${si(x, "s")}`;
      return;
    }
    if (!r?.x) return;
    this.$(".readout").textContent = x === null ? "" : `${r.x.name} = ${si(x, r.x.unit)}`;
    this.cursorVals.clear();
    const rows = this.shown();
    for (const { name, v } of vals) {
      const row = rows.find((x) => x.key === name);
      this.cursorVals.set(name, v);
      const el = this.el.querySelector(`[data-val="${CSS.escape(name)}"]`);
      if (el) el.textContent = v === null ? "—" : row?.t.db ? `${v.toFixed(2)} dB` : si(v, row?.t.unit || "");
    }
    this.decorate();
  }

  /** Show a stored result (a chat plot's "Open in Simulation") with all its data and traces.
   *  A result that cannot be shown is reported like a failed run; the workspace stays as it was. */
  async showResult(id: string): Promise<void> {
    if (!this.loaded) {
      this.loaded = true;
      this.firstLoad = this.load();
    }
    await this.firstLoad?.catch(() => undefined); // the view's own first load must not land on top
    try {
      const rec = await simResult(id);
      if (rec.state === "running") throw new Error(`result ${id} is still running`);
      if (rec.state === "failed") throw new Error(rec.error || "the stored simulation failed");
      const r = rec.result;
      if (!r || typeof r !== "object" || !r.x || !Array.isArray(r.x.values) || !Array.isArray(r.traces)) throw new Error("this result has no data");
      this.result = { ok: true, analysis: "", directive: null, measures: {}, errors: [], log: "", ...(r as Partial<SimResult>), x: r.x, traces: r.traces }; // a stored result may lack the run-only fields
      this.stored = true;
      this.hiddenTraces.clear();
      this.cursorVals.clear();
      this.plotResult(false);
      this.results();
      this.decorate();
      this.inspect(this.editor.state.selected);
      this.ctx.status(`stored result ${id}: ${r.traces.length} traces, ${r.x.values.length} points`);
    } catch (err) {
      const msg = err instanceof ApiError && err.status === 404 ? `result ${id} not found` : err instanceof Error ? err.message : String(err);
      this.ctx.toast(`simulation: ${msg}`, true);
    }
  }

  private results(): void {
    const r = this.result;
    const box = this.$(".results");
    this.$(".netlist").textContent = r?.netlist || (this.mode === "deck" ? this.$<HTMLTextAreaElement>(".deck-text").value : "run once to see the netlist");
    if (!r) {
      box.innerHTML = '<div class="sub">no run yet</div>';
      return;
    }
    const doc = this.doc;
    let html = r.errors.map((e) => `<div class="err">${esc(e)}</div>`).join("");
    const hint = unreadableHint(r.unreadable_power_nets || []);
    if (hint) html += `<div class="warn">${esc(hint)}</div>`;
    if (r.summary) html += `<h3>Summary</h3><pre class="sim-summary mono">${esc(r.summary)}</pre>`;
    const handled = modelSummary(r.models);
    if (handled.length) html += `<h3>Models</h3><div class="sim-models">${handled.map((l) => `<div>${esc(l)}</div>`).join("")}</div>`;
    if (r.op && this.mode === "circuit" && doc) {
      const nets = doc.nets.filter((n) => !isGround(n.name) && r.op_nets?.[String(n.id)] !== undefined);
      html += `<h3>Node voltages</h3><table class="pins">${nets.map((n) => `<tr><td>${esc(n.name.replace(/^\//, ""))}</td><td>${esc(si(r.op_nets![String(n.id)] ?? NaN, "V"))}</td></tr>`).join("")}</table>`;
      const refs = Object.entries(r.op_refs || {});
      if (refs.length) html += `<h3>Currents</h3><table class="pins">${refs.map(([k, v]) => `<tr><td>${esc(k)}</td><td>${esc(si(v ?? NaN, "A"))}</td></tr>`).join("")}</table>`;
    } else if (r.op) {
      html += `<table class="pins">${Object.entries(r.op).map(([k, v]) => `<tr><td>${esc(k)}</td><td>${esc(si(v ?? NaN))}</td></tr>`).join("")}</table>`;
    }
    const meas = Object.entries(r.measures);
    if (meas.length) html += `<h3>Measures</h3><table class="pins">${meas.map(([k, v]) => `<tr><td>${esc(k)}</td><td>${v === null ? "—" : esc(si(v))}</td></tr>`).join("")}</table>`;
    html += `<details><summary>ngspice log</summary><pre>${esc(r.log)}</pre></details>`;
    box.innerHTML = html;
  }

  // ---- deck mode ---------------------------------------------------------------------- //

  private gutter(): void {
    const n = this.$<HTMLTextAreaElement>(".deck-text").value.split("\n").length;
    this.$(".gutter").textContent = Array.from({ length: n }, (_, i) => String(i + 1)).join("\n");
  }

  private async openDeck(file: string): Promise<void> {
    const ticket = ++this.deckSeq;
    try {
      const out = await simDeck(file);
      if (ticket !== this.deckSeq) return;
      this.$<HTMLTextAreaElement>(".deck-text").value = out.text;
      this.savedText = out.text;
      this.gutter();
      this.deckInfo(out.info);
      this.ctx.meta("sim", `SPICE deck: ${out.info.components.length} components`, "");
    } catch (err) {
      this.ctx.toast(`deck: ${err instanceof Error ? err.message : err}`, true);
    }
  }

  private deckInfo(info: DeckInfo): void {
    this.sources(info);
    this.$(".deck-meta").textContent = `${info.components.length} components, ${info.nets.length} nets` +
      (info.analyses.length ? `, deck: ${info.analyses.join(", ")}` : ", no analysis in deck");
  }

  private async saveDeck(): Promise<void> {
    if (this.mode !== "deck") return;
    try {
      const out = await simSave(this.file, this.$<HTMLTextAreaElement>(".deck-text").value);
      this.dirty = false;
      this.savedText = this.$<HTMLTextAreaElement>(".deck-text").value;
      this.draft.saved(this.file);
      this.deckInfo(out.info);
      this.ctx.toast(`saved ${this.file}`);
    } catch (err) {
      this.ctx.toast(`save failed: ${err instanceof Error ? err.message : err}`, true);
    }
  }

  // ---- workspace ---------------------------------------------------------------------- //

  show(): void {
    this.el.hidden = false;
    this.editor.active = this.mode === "circuit";
    if (!this.loaded) {
      this.loaded = true;
      this.firstLoad = this.load();
    } else {
      this.renderFiles();
      this.editor.ensureFit();
      this.editor.redraw();
    }
    this.plot.draw();
  }

  hide(): void {
    this.el.hidden = true;
    this.editor.active = false;
  }

  async setFile(file: string): Promise<void> {
    await this.open(file);
  }

  /** Crash recovery: open the deck and put the autosaved text into the editor, unsaved. */
  async restoreDraft(file: string, text: string): Promise<boolean> {
    if (!this.loaded) {
      this.loaded = true;
      this.firstLoad = this.load();
    }
    await this.firstLoad?.catch(() => undefined);     // the view's own first load must not land on top
    await this.refreshFiles();
    if (!this.decks.includes(file)) return false;
    this.dirty = false;
    if (this.file !== file) await this.open(file);
    else {
      this.setMode("deck");
      await this.openDeck(file);
    }
    if (this.file !== file || this.mode !== "deck") return false;
    const editor = this.$<HTMLTextAreaElement>(".deck-text");
    editor.value = text;
    this.dirty = true;
    this.gutter();
    this.draft.change(file, () => ({ data: { text: editor.value }, file, summary: textSummary(editor.value, this.savedText) }));
    return true;
  }

  async load(): Promise<void> {
    await this.refreshFiles();
    const circuits = this.ctx.files("sch").map((f) => f.path);
    const remembered = load<string>("file", "");
    const pick = [remembered].find((f) => circuits.includes(f) || this.decks.includes(f)) || circuits.find((f) => f.startsWith("sim/"));
    if (pick) await this.open(pick);
    else {
      this.setMode("circuit");
      this.$(".sim-empty").hidden = false;
      this.ctx.meta("sim", "no simulation circuit yet", "");
    }
  }

  onChanged(ev: DocChanged): void {
    if (ev.file.endsWith(".kicad_sch") && !this.ctx.files("sch").some((f) => f.path === ev.file)) this.renderFiles();
    if (ev.file !== this.file || ev.removed || ev.client === CLIENT_ID || this.mode !== "circuit") return;
    const before = this.doc;
    void fetchSchematic(this.file).then((doc) => {
      this.applyDoc(doc, true);
      if (!before) return;
      const d = diffSchematic(before, doc);
      this.editor.flash([...d.added, ...d.changed]);
      this.ctx.agentChange(ev.actor || "external", this.file, d.summary, d.focus, () => {
        if (d.focus) this.editor.focus(d.focus);
      });
      this.liveRun();
    }).catch(() => undefined);
  }

  key(e: KeyboardEvent): boolean {
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      void this.run();
      return true;
    }
    if (e.key === RERUN_KEY && !e.metaKey && !e.ctrlKey && !e.altKey) {
      this.rerunLast();
      return true;
    }
    if (this.mode !== "circuit") return false;
    if (this.editor.key(e)) return true;
    if (e.metaKey || e.ctrlKey || e.altKey) return false;
    const k = e.key.toLowerCase();
    if (k === "w") this.editor.use("wire");
    else if (k === "l") this.editor.use("label");
    else if (k === "p") this.probeTool();
    else if (k === "g") void this.place("power:GND");
    else if (k === "escape") this.editor.use("select");
    else return false;
    return true;
  }

  find(q: string): boolean {
    const needle = q.trim().toLowerCase();
    if (this.mode === "circuit" && this.doc) {
      const sym = this.doc.symbols.find((s) => s.ref.toLowerCase() === needle);
      if (sym) {
        this.editor.focusRef(sym.ref);
        return true;
      }
      const net = this.doc.nets.find((n) => n.name.toLowerCase().replace(/^\//, "") === needle.replace(/^\//, ""));
      if (net) {
        this.editor.highlightNet(net.id);
        return true;
      }
    }
    return false;
  }

  fit(): void {
    if (this.mode === "circuit") this.editor.fit();
    this.plot.reset();
  }

  zoomBy(factor: number): void {
    if (this.mode === "circuit") this.editor.zoomBy(factor);
  }

  toScreen(p: Pt): Pt | null {
    return this.mode === "circuit" && !this.el.hidden ? this.stagePoint(this.editor.vp.toScreen(p)) : null;
  }

  themeChanged(): void {
    this.editor.redraw();
    this.plot.draw();
  }
}
